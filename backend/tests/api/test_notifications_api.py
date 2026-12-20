"""Phase 9: notifications (NOT-01 to NOT-03), end to end.

The pipeline runs for real (inline dispatch), with the analysis and scoring answers scripted
through the local model server. Emails go through the outbox sweep to the real development
inbox (Mailpit).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from app.core.tenancy import TenantContext
from app.services import maintenance, notifications
from app.services.jobs import JobContext
from tests.api.conftest import API, Account, Mailpit, upload_call
from tests.api.test_analysis_job import (
    MOCK,
    _Chat,
    chat,  # noqa: F401  (fixture)
    local_profile,
    set_analysis,
    sweep_ctx,
)
from tests.api.test_qa_api import detail, new_call, org, scorecard, scored  # noqa: F401
from tests.unit.test_sentiment_analysis import answer


def escalated() -> str:
    body = answer()
    body["outcome"]["escalation"] = {
        "kind": "requested",
        "reason": "Asked for a manager",
        "evidence": [{"segment": 1, "quote": "Test transcript 2"}],
    }
    return json.dumps(body)


async def inbox(client: AsyncClient, who: Account, **params: Any) -> dict[str, Any]:
    r = await client.get(f"{API}/notifications", headers=who.headers, params=params)
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


def kinds(page: dict[str, Any]) -> list[str]:
    return sorted(n["type"] for n in page["items"])


async def email_states(owner_engine: AsyncEngine) -> dict[str, str]:
    async with owner_engine.connect() as conn:
        rows = await conn.execute(text("SELECT type, email_status FROM notifications"))
    return {f"{t}": s for t, s in rows}


async def test_processing_events_reach_the_right_people(
    client: AsyncClient,
    app: FastAPI,
    settings: Settings,
    storage: Any,
    org: dict[str, Any],  # noqa: F811
    chat: type[_Chat],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    mailpit: Mailpit,
    owner_engine: AsyncEngine,
) -> None:
    admin = org["admin"]
    r = await client.patch(
        f"{API}/organization", headers=admin.headers, json={"settings": {"low_score_threshold": 80}}
    )
    assert r.status_code == 200, r.text
    await scorecard(client, admin)
    await set_analysis(client, org["root"], local_profile(chat, monkeypatch))
    chat.replies = [(200, escalated()), (200, scored())]  # QA 73.33% < 80%
    call_id = await new_call(client, org, 440)
    assert (await detail(client, org, call_id))["status"] == "completed"

    mine = await inbox(client, admin)
    assert kinds(mine) == ["call_processed", "escalation", "low_qa_score"]
    assert mine["unread"] == 3
    by_type = {n["type"]: n for n in mine["items"]}
    assert by_type["low_qa_score"]["title"] == "Low QA score: 73.33%"
    assert "threshold is 80%" in by_type["low_qa_score"]["body"]
    assert "AI draft" in by_type["low_qa_score"]["body"]
    assert by_type["escalation"]["body"] == "Ravi's call was escalated: Asked for a manager"
    assert "transcribed, analysed and scored. QA score 73.33%" in by_type["call_processed"]["body"]
    assert all(n["link"] == f"/calls/{call_id}" for n in mine["items"])
    # The team's supervisor hears about the alerts, not the processing; others hear nothing.
    assert kinds(await inbox(client, org["sup1"])) == ["escalation", "low_qa_score"]
    assert (await inbox(client, org["sup2"]))["total"] == 0
    assert (await inbox(client, org["ravi"]))["total"] == 0

    # The outbox sweep emails them (all three preferences are on by default).
    ctx = sweep_ctx(app, settings, storage)
    assert await maintenance.deliver_notification_emails(ctx) == {"sent": 5, "failed": 0}
    assert set((await email_states(owner_engine)).values()) == {"sent"}
    assert await maintenance.deliver_notification_emails(ctx) == {"sent": 0, "failed": 0}
    messages = await mailpit.messages_to(admin.email, expect=3)
    subjects = sorted(m["Subject"] for m in messages)
    assert subjects == [
        "CallMind AI: A call is ready",
        "CallMind AI: Escalation on a call",
        "CallMind AI: Low QA score: 73.33%",
    ]
    assert f"http://localhost:5173/calls/{call_id}" in messages[0]["Text"]

    # Running the event hook again for the same jobs adds nothing (deduplicated).
    async with owner_engine.connect() as conn:
        job_ids = (
            (
                await conn.execute(
                    text("SELECT id FROM processing_jobs WHERE call_id = :c"), {"c": call_id}
                )
            )
            .scalars()
            .all()
        )
    job_ctx = JobContext(app.state.db_session_factory, storage, settings)
    for job_id in job_ids:
        await notifications.after_job(
            job_ctx, TenantContext.for_tenant(admin.organization_id), job_id
        )
    assert (await inbox(client, admin))["total"] == 3

    # Read state is per person.
    first = mine["items"][0]["id"]
    r = await client.post(f"{API}/notifications/{first}/read", headers=org["sup1"].headers)
    assert r.status_code == 404  # not theirs
    r = await client.post(f"{API}/notifications/{first}/read", headers=admin.headers)
    assert r.json()["read_at"] is not None
    assert (
        await client.get(f"{API}/notifications/unread-count", headers=admin.headers)
    ).json() == {"unread": 2}
    assert (await inbox(client, admin, unread_only="true"))["total"] == 2
    assert (
        await client.post(f"{API}/notifications/read-all", headers=admin.headers)
    ).status_code == 204
    assert (await inbox(client, admin))["unread"] == 0
    assert (await inbox(client, org["sup1"]))["unread"] == 2  # untouched


async def test_failures_notify_the_uploader_and_preferences_control_email(
    client: AsyncClient,
    org: dict[str, Any],  # noqa: F811
    chat: type[_Chat],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    owner_engine: AsyncEngine,
) -> None:
    admin = org["admin"]
    r = await client.patch(
        f"{API}/organization",
        headers=admin.headers,
        json={"settings": {"notifications": {"processing_failed": False}}},
    )
    assert r.status_code == 200, r.text
    await set_analysis(client, org["root"], local_profile(chat, monkeypatch))
    chat.replies = [(200, "nope"), (200, "still nope")]  # analysis fails after one repair
    call_id = await new_call(client, org, 520)
    assert (await detail(client, org, call_id))["failure_code"] == "analysis_invalid_output"
    page = await inbox(client, admin)
    assert kinds(page) == ["call_failed"]
    assert page["items"][0]["title"] == "A call couldn't be processed"
    assert (await email_states(owner_engine)) == {"call_failed": "none"}  # email turned off

    # A recording that isn't audio fails validation: also reported.
    data = b"RIFF\x24\x08\x00\x00WAVE" + bytes(range(256)) * 20
    r = await upload_call(client, admin, org["ravi_id"], data)
    assert r.status_code == 200, r.text
    assert (await detail(client, org, r.json()["id"]))["status"] == "failed"
    assert kinds(await inbox(client, admin)) == ["call_failed", "call_failed"]


async def test_test_model_results_never_raise_alerts(
    client: AsyncClient,
    org: dict[str, Any],  # noqa: F811
) -> None:
    admin = org["admin"]
    await client.patch(
        f"{API}/organization",
        headers=admin.headers,
        json={"settings": {"low_score_threshold": 100}},
    )
    await scorecard(client, admin)
    await set_analysis(client, org["root"], MOCK)
    call_id = await new_call(client, org, 600)
    assert (await detail(client, org, call_id))["status"] == "completed"
    assert kinds(await inbox(client, admin)) == ["call_processed"]
    assert (await inbox(client, org["sup1"]))["total"] == 0


async def test_plan_usage_and_trial_warnings(
    client: AsyncClient,
    app: FastAPI,
    settings: Settings,
    storage: Any,
    org: dict[str, Any],  # noqa: F811
    owner_engine: AsyncEngine,
) -> None:
    admin = org["admin"]
    ctx = sweep_ctx(app, settings, storage)
    await set_analysis(client, org["root"], MOCK)
    call_id = await new_call(client, org, 700)
    limit = (await client.get(f"{API}/analytics/overview", headers=admin.headers)).json()["usage"][
        "minutes_limit"
    ]
    assert limit

    async def use(share: float) -> None:
        async with owner_engine.begin() as conn:
            await conn.execute(
                text("UPDATE recordings SET duration_seconds = :s WHERE call_id = :c"),
                {"s": limit * 60 * share, "c": call_id},
            )

    assert await maintenance.check_plan_usage(ctx) == {"notified": 0}
    await use(0.85)
    assert await maintenance.check_plan_usage(ctx) == {"notified": 1}  # one admin
    assert await maintenance.check_plan_usage(ctx) == {"notified": 0}  # once a month
    await use(1.0)
    assert await maintenance.check_plan_usage(ctx) == {"notified": 1}
    titles = sorted(
        n["title"]
        for n in (await inbox(client, admin, page_size=50))["items"]
        if n["type"] == "usage_limit"
    )
    assert titles == [
        "You've used 85% of this month's call minutes",
        "You've used all of this month's call minutes",
    ]

    assert await maintenance.check_trials(ctx) == {"notified": 0, "expired": 0}  # 14 days left
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("UPDATE subscriptions SET trial_ends_at = :t WHERE organization_id = :o"),
            {"t": datetime.now(UTC) + timedelta(days=2, hours=1), "o": admin.organization_id},
        )
    assert await maintenance.check_trials(ctx) == {"notified": 1, "expired": 0}
    assert await maintenance.check_trials(ctx) == {"notified": 0, "expired": 0}
    trial = next(n for n in (await inbox(client, admin))["items"] if n["type"] == "trial_ending")
    assert trial["title"] == "Your trial ends in 3 days"
    # Plan and trial warnings are always emailed.
    states = await email_states(owner_engine)
    assert states["usage_limit"] == states["trial_ending"] == "pending"


async def test_notifications_need_an_organization(client: AsyncClient, org: dict[str, Any]) -> None:  # noqa: F811
    r = await client.get(f"{API}/notifications", headers=org["root"].headers)
    assert r.status_code == 403
