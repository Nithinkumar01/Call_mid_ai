"""Phase 10: usage ledger, subscription view, reports and the platform job monitor.

Light, end to end: the real pipeline (inline dispatch) with scripted model answers.
"""

from __future__ import annotations

import csv
import io
import json
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from app.services import maintenance
from app.services.reports import safe
from tests.api.conftest import API, upload_call
from tests.api.test_analysis_job import (
    MOCK,
    _Chat,
    chat,  # noqa: F401  (fixture)
    local_profile,
    set_analysis,
    sweep_ctx,
)
from tests.api.test_qa_api import detail, new_call, org, scorecard, scored  # noqa: F401
from tests.media import wav_bytes
from tests.unit.test_sentiment_analysis import answer


def test_csv_cells_never_run_as_formulas() -> None:
    assert [safe(v) for v in ("=SUM(A1)", "+1", "-2", "@x", "ok", None, True, 3)] == [
        "'=SUM(A1)",
        "'+1",
        "'-2",
        "'@x",
        "ok",
        "",
        "yes",
        "3",
    ]


def rows(body: str) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(body.lstrip("\ufeff"))))


async def test_usage_is_metered_and_shown_on_the_subscription(
    client: AsyncClient,
    org: dict[str, Any],  # noqa: F811
    chat: type[_Chat],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    owner_engine: AsyncEngine,
) -> None:
    admin = org["admin"]
    await scorecard(client, admin)
    await set_analysis(client, org["root"], local_profile(chat, monkeypatch))
    chat.replies = [(200, json.dumps(answer())), (200, scored())]
    call_id = await new_call(client, org, 440)
    assert (await detail(client, org, call_id))["status"] == "completed"
    async with owner_engine.connect() as conn:
        kinds = (
            await conn.execute(text("SELECT kind, is_test_data FROM usage_records ORDER BY kind"))
        ).all()
    # The transcript comes from the test speech model; analysis and scoring from a real one.
    assert kinds == [("analysis", False), ("evaluation", False), ("transcription", True)]

    sub = (await client.get(f"{API}/subscription", headers=admin.headers)).json()
    assert sub["subscription"]["plan_code"] == "growth"
    assert sub["billing"] == {"mode": "manual_invoicing", "gateway": None}
    assert (sub["usage"]["seats_used"], sub["usage"]["seats_limit"]) == (4, 75)
    month = sub["history"][-1]
    assert min(month["analysis_tokens"], month["evaluation_tokens"]) > 0
    assert month["test_events"] == 1  # the test transcription, kept out of the totals
    assert month["transcribed_minutes"] == "0.0"
    assert len(sub["history"]) == 6
    assert [p["code"] for p in sub["plans"] if p["current"]] == ["growth"]
    for who in ("sup1", "ravi"):
        assert (
            await client.get(f"{API}/subscription", headers=org[who].headers)
        ).status_code == 403
    # The ledger can't be rewritten by the application.
    r = await client.delete(f"{API}/calls/{call_id}", headers=admin.headers)
    assert r.status_code in (200, 204)
    async with owner_engine.connect() as conn:
        assert (await conn.execute(text("SELECT count(*) FROM usage_records"))).scalar() == 3


async def test_reports_follow_scope_and_are_safe_to_open(
    client: AsyncClient,
    org: dict[str, Any],  # noqa: F811
) -> None:
    admin = org["admin"]
    await scorecard(client, admin)
    await set_analysis(client, org["root"], MOCK)
    r = await upload_call(
        client, admin, org["ravi_id"], wav_bytes(11.0, tone=500), customer_ref="CUST-1"
    )
    call_id = r.json()["id"]
    assert (await detail(client, org, call_id))["status"] == "completed"

    r = await client.get(f"{API}/reports/calls.csv", headers=admin.headers)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"]
    (row,) = rows(r.text)
    assert row["Customer ref"] == "CUST-1"
    assert row["Call ID"] == call_id
    assert row["Customer sentiment"] == ""  # the mock analysis is only included when asked for…
    r = await client.get(
        f"{API}/reports/calls.csv", headers=admin.headers, params={"include_test_data": "true"}
    )
    (row,) = rows(r.text)
    assert row["Customer sentiment"] != ""  # …then it is, and marked
    assert row["Test data"] == "yes"

    agents = rows((await client.get(f"{API}/reports/agents.csv", headers=admin.headers)).text)
    assert [a["Calls"] for a in agents] == ["1"]
    assert (
        len(rows((await client.get(f"{API}/reports/teams.csv", headers=admin.headers)).text)) == 1
    )
    quality = (
        await client.get(
            f"{API}/reports/quality", headers=admin.headers, params={"include_test_data": "true"}
        )
    ).json()["rows"]
    assert quality
    assert all(q["evaluations"] == 1 for q in quality)
    assert quality[0]["criterion"] != quality[0]["criterion_key"]  # titles resolved
    assert (
        await client.get(f"{API}/reports/quality.csv", headers=admin.headers)
    ).status_code == 200

    # A supervisor of another team sees an empty report; agents can't export at all.
    assert (
        rows((await client.get(f"{API}/reports/calls.csv", headers=org["sup2"].headers)).text) == []
    )
    assert (
        len(rows((await client.get(f"{API}/reports/calls.csv", headers=org["sup1"].headers)).text))
        == 1
    )
    assert (
        await client.get(f"{API}/reports/calls.csv", headers=org["ravi"].headers)
    ).status_code == 403
    assert (
        await client.get(f"{API}/reports/calls.csv", headers=org["root"].headers)
    ).status_code == 403


async def test_platform_plan_changes_trials_and_job_retry(
    client: AsyncClient,
    app: FastAPI,
    settings: Settings,
    storage: Any,
    org: dict[str, Any],  # noqa: F811
    chat: type[_Chat],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    owner_engine: AsyncEngine,
) -> None:
    root, admin = org["root"], org["admin"]
    org_id = str(admin.organization_id)
    path = f"{API}/platform/organizations/{org_id}/subscription"
    # 4 seats are in use: a plan with fewer is refused, with the numbers.
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE plans SET limits = jsonb_set(limits, '{seats}', '3') WHERE code = 'starter'"
            )
        )
    try:
        r = await client.put(
            path,
            headers=root.headers,
            json={"plan_code": "starter", "status": "active", "reason": "Downgrade"},
        )
        assert r.status_code == 409
        assert r.json()["error"]["details"]["seats"] == {
            "used": 4,
            "limit": 3,
        }
    finally:
        async with owner_engine.begin() as conn:
            await conn.execute(
                text(
                    "UPDATE plans SET limits = jsonb_set(limits, '{seats}', '15') "
                    "WHERE code = 'starter'"
                )
            )
    r = await client.put(
        path,
        headers=root.headers,
        json={"plan_code": "starter", "status": "active", "reason": "Invoice 42 paid"},
    )
    assert r.status_code == 200, r.text
    assert (r.json()["plan_code"], r.json()["subscription_status"], r.json()["status"]) == (
        "starter",
        "active",
        "active",
    )
    async with owner_engine.connect() as conn:
        history = (
            (
                await conn.execute(
                    text(
                        "SELECT status FROM subscriptions WHERE organization_id = :o "
                        "ORDER BY created_at"
                    ),
                    {"o": org_id},
                )
            )
            .scalars()
            .all()
        )
    assert history == ["cancelled", "active"]  # the old one is kept
    assert (
        await client.put(
            path,
            headers=admin.headers,
            json={"plan_code": "enterprise", "status": "active", "reason": "Myself"},
        )
    ).status_code == 403

    # A trial past its end stops being live.
    r = await client.put(
        path,
        headers=root.headers,
        json={"plan_code": "trial", "status": "trialing", "reason": "Back to trial"},
    )
    assert r.json()["subscription_status"] == "trialing"
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE subscriptions SET trial_ends_at = now() - interval '1 hour' "
                "WHERE organization_id = :o AND status = 'trialing'"
            ),
            {"o": org_id},
        )
    ctx = sweep_ctx(app, settings, storage)
    assert (await maintenance.check_trials(ctx))["expired"] == 1
    sub = (await client.get(f"{API}/subscription", headers=admin.headers)).json()
    assert sub["subscription"]["status"] == "expired"
    r = await client.put(
        path,
        headers=root.headers,
        json={"plan_code": "growth", "status": "active", "reason": "Paid"},
    )
    assert r.status_code == 200

    # Failed analysis shows in the monitor and can be retried by the platform admin.
    await set_analysis(client, root, local_profile(chat, monkeypatch))
    chat.replies = [(200, "nope"), (200, "still nope")]
    call_id = await new_call(client, org, 610)
    jobs = (
        await client.get(f"{API}/platform/jobs", headers=root.headers, params={"status": "failed"})
    ).json()
    failed = [j for j in jobs["items"] if j["call_id"] == call_id]
    assert [(j["kind"], j["retryable"]) for j in failed] == [("analyze_call", True)]
    assert jobs["failed_by_error"].get("analysis_invalid_output") == 1
    assert (await client.get(f"{API}/platform/jobs", headers=admin.headers)).status_code == 403
    chat.replies = [(200, json.dumps(answer()))]
    r = await client.post(f"{API}/platform/jobs/{failed[0]['id']}/retry", headers=root.headers)
    assert r.status_code == 202, r.text
    assert (await detail(client, org, call_id))["status"] == "analyzed"
    r = await client.post(f"{API}/platform/jobs/{failed[0]['id']}/retry", headers=root.headers)
    assert r.json()["error"]["code"] in ("not_retryable", "superseded")
