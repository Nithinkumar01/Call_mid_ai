"""Phase 8: QA scorecards, automatic AI scoring and human review, end to end.

The pipeline runs for real (inline dispatch): upload, validation, transcription (test provider),
analysis, then QA scoring. The model is either the development mock or the real
OpenAI-compatible adapter over HTTP against a local server whose replies each test scripts.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.cli import _create_platform_admin
from app.core.config import Settings
from app.services import maintenance
from tests.api.conftest import (
    API,
    STRONG_PASSWORD,
    Account,
    Mailpit,
    invite_member,
    login,
    register,
    set_plan,
    upload_call,
)
from tests.api.test_analysis_job import (
    MOCK,
    _Chat,
    chat,  # noqa: F401  (fixture)
    jobs,
    local_profile,
    set_analysis,
    sweep_ctx,
)
from tests.api.test_transcription import TEST_PROFILE, configure
from tests.media import wav_bytes
from tests.unit.test_sentiment_analysis import answer

SCORECARD = {
    "name": "Support calls",
    "description": "Standard support scorecard",
    "criteria": [
        {"key": "greeting", "title": "Greets the customer", "kind": "yes_no", "max_points": 5},
        {"key": "solved", "title": "Resolves the issue", "max_points": 10},
        {
            "key": "disclosure",
            "title": "Reads the recording disclosure",
            "kind": "yes_no",
            "max_points": 5,
            "critical": True,
            "compliance": True,
        },
    ],
    "critical_fail_mode": "cap",
    "cap_percent": 50,
}


def scored(**overrides: dict[str, Any]) -> str:
    """A scorecard answer quoting the test transcript ("[Test transcript N — …]")."""

    def item(result: str, points: float, *evidence: tuple[int, str]) -> dict[str, Any]:
        return {
            "result": result,
            "points": points,
            "explanation": f"Judged {result}.",
            "evidence": [{"segment": s, "quote": q} for s, q in evidence],
        }

    criteria = {
        "greeting": item("met", 0, (0, "Test transcript 1")),
        "solved": item("partially_met", 6, (1, "Test transcript 2")),
        "disclosure": item("met", 0),  # no quote: becomes "insufficient evidence"
    }
    criteria.update(overrides)
    return json.dumps({"criteria": criteria})


@pytest.fixture(autouse=True)
def _bucket(storage: Any) -> None:
    """These tests upload real audio."""


@pytest.fixture
async def org(client: AsyncClient, settings: Settings, mailpit: Mailpit) -> dict[str, Any]:
    """Admin; team Alpha (supervisor sup1, agent ravi); team Beta (supervisor sup2)."""
    assert await _create_platform_admin("root@callmind.example.com", "Root", STRONG_PASSWORD) == 0
    root = await login(client, settings, "root@callmind.example.com")
    await configure(client, root, TEST_PROFILE, active="dev-test")
    admin = await register(client, settings)
    assert admin.organization_id is not None
    await set_plan(settings, admin.organization_id, "growth")
    people: dict[str, tuple[str, Account]] = {}
    for name, role in (("sup1", "supervisor"), ("sup2", "supervisor"), ("ravi", "agent")):
        people[name] = await invite_member(
            client, settings, mailpit, admin, f"{name}@acme.example.com", role
        )
    for team_name, members in (
        ("Alpha", (("sup1", "supervisor"), ("ravi", "agent"))),
        ("Beta", (("sup2", "supervisor"),)),
    ):
        team = (
            await client.post(f"{API}/teams", headers=admin.headers, json={"name": team_name})
        ).json()
        for person, role in members:
            r = await client.post(
                f"{API}/teams/{team['id']}/members",
                headers=admin.headers,
                json={"user_id": people[person][0], "role": role},
            )
            assert r.status_code == 200, r.text
    return {
        "root": root,
        "admin": admin,
        **{k: v[1] for k, v in people.items()},
        "ravi_id": people["ravi"][0],
    }


async def new_call(client: AsyncClient, org: dict[str, Any], tone: int) -> str:
    r = await upload_call(client, org["admin"], org["ravi_id"], wav_bytes(11.0, tone=tone))
    assert r.status_code == 200, r.text
    call_id: str = r.json()["id"]
    return call_id


async def detail(client: AsyncClient, org: dict[str, Any], call_id: str) -> dict[str, Any]:
    body: dict[str, Any] = (
        await client.get(f"{API}/calls/{call_id}", headers=org["admin"].headers)
    ).json()
    return body


async def scorecard(client: AsyncClient, admin: Account, **changes: Any) -> dict[str, Any]:
    r = await client.post(
        f"{API}/qa/templates", headers=admin.headers, json={**SCORECARD, **changes}
    )
    assert r.status_code == 201, r.text
    body: dict[str, Any] = r.json()
    return body


# --- scorecards ----------------------------------------------------------------------------------


async def test_scorecards_are_versioned_and_one_is_the_default(
    client: AsyncClient, org: dict[str, Any]
) -> None:
    admin = org["admin"].headers
    first = await scorecard(client, org["admin"])
    assert (first["is_default"], first["current_version"], first["max_score"]) == (True, 1, 20)
    second = await scorecard(client, org["admin"], name="Sales calls")
    assert second["is_default"] is False

    r = await client.post(f"{API}/qa/templates", headers=admin, json=SCORECARD)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "template_name_taken")
    r = await client.post(
        f"{API}/qa/templates", headers=admin, json={**SCORECARD, "name": "x", "cap_percent": None}
    )
    assert r.status_code == 422

    edited = {**SCORECARD, "criteria": SCORECARD["criteria"][:2]}  # type: ignore[index]
    r = await client.put(f"{API}/qa/templates/{first['id']}", headers=admin, json=edited)
    v2 = r.json()
    assert (v2["current_version"], v2["max_score"], len(v2["criteria"])) == (2, 15, 2)
    assert [v["version"] for v in v2["versions"]] == [2, 1]
    assert v2["version_id"] != first["version_id"]

    r = await client.post(f"{API}/qa/templates/{second['id']}/default", headers=admin)
    assert r.json()["is_default"] is True
    assert (await client.get(f"{API}/qa/templates/{first['id']}", headers=admin)).json()[
        "is_default"
    ] is False
    archived = (
        await client.post(f"{API}/qa/templates/{second['id']}/archive", headers=admin)
    ).json()
    assert (archived["status"], archived["is_default"]) == ("archived", False)
    for path, body in (("", SCORECARD), ("/default", None)):
        method = "PUT" if not path else "POST"
        r = await client.request(
            method, f"{API}/qa/templates/{second['id']}{path}", headers=admin, json=body
        )
        assert r.json()["error"]["code"] == "template_archived"
    listed = (await client.get(f"{API}/qa/templates?status=active", headers=admin)).json()
    assert [t["name"] for t in listed] == ["Support calls"]
    r = await client.post(f"{API}/qa/templates/{second['id']}/unarchive", headers=admin)
    assert r.json()["status"] == "active"

    # Supervisors read scorecards; only admins change them. Agents see neither.
    sup = org["sup1"].headers
    assert (await client.get(f"{API}/qa/templates", headers=sup)).status_code == 200
    assert (
        await client.post(f"{API}/qa/templates", headers=sup, json=SCORECARD)
    ).status_code == 403
    assert (await client.get(f"{API}/qa/templates", headers=org["ravi"].headers)).status_code == 403


# --- automatic scoring and review ---------------------------------------------------------


async def test_calls_are_scored_reviewed_and_finalized(
    client: AsyncClient,
    org: dict[str, Any],
    chat: type[_Chat],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    owner_engine: AsyncEngine,
) -> None:
    admin, sup1, sup2, agent = (org[k].headers for k in ("admin", "sup1", "sup2", "ravi"))
    template = await scorecard(client, org["admin"])
    await set_analysis(client, org["root"], local_profile(chat, monkeypatch))
    chat.replies = [(200, json.dumps(answer())), (200, scored())]
    call_id = await new_call(client, org, 440)

    call = await detail(client, org, call_id)
    assert (call["status"], call["has_evaluation"], call["can_reevaluate"]) == (
        "completed",
        True,
        True,
    )
    assert [k for k, *_ in await jobs(owner_engine, call_id)][-2:] == [
        "analyze_call",
        "evaluate_call",
    ]
    request = chat.requests[1]
    assert request["response_format"]["json_schema"]["name"] == "qa_evaluation"
    assert "<<<TRANSCRIPT " in request["messages"][1]["content"]

    ev = (await client.get(f"{API}/calls/{call_id}/evaluation", headers=admin)).json()
    assert (ev["template_id"], ev["template_version"], ev["status"]) == (
        template["id"],
        1,
        "ai_completed",
    )
    results = {s["criterion_key"]: (s["ai_result"], s["ai_points"]) for s in ev["scores"]}
    assert results == {
        "greeting": ("met", "5.00"),
        "solved": ("partially_met", "6.00"),
        "disclosure": ("insufficient_evidence", None),
    }
    assert (ev["final_points"], ev["final_max_points"], ev["final_percent"]) == (
        "11.00",
        "15.00",
        "73.33",
    )
    assert ev["needs_review"] is True
    assert ev["is_test_data"] is False
    assert ev["evidence_dropped"] == 1
    assert ev["estimated_cost_usd"] == "0.002"  # 1,500 * $1/M + 250 * $2/M
    assert ev["can_review"] is True
    assert ev["scores"][0]["evidence"][0]["quote"] == "Test transcript 1"

    # Scope: the team's supervisor sees it (without cost); another team's doesn't; the agent
    # doesn't see an unreviewed AI draft about themselves.
    as_sup = (await client.get(f"{API}/calls/{call_id}/evaluation", headers=sup1)).json()
    assert (as_sup["id"], as_sup["estimated_cost_usd"]) == (ev["id"], None)
    assert (await client.get(f"{API}/calls/{call_id}/evaluation", headers=sup2)).status_code == 404
    r = await client.get(f"{API}/calls/{call_id}/evaluation", headers=agent)
    assert (r.status_code, r.json()["error"]["code"]) == (404, "no_evaluation")
    assert (await client.get(f"{API}/evaluations/{ev['id']}", headers=agent)).status_code == 404
    queue = (await client.get(f"{API}/evaluations?needs_review=true", headers=sup1)).json()
    assert [i["id"] for i in queue["items"]] == [ev["id"]]
    assert queue["items"][0]["agent_name"] == "Ravi"
    assert (await client.get(f"{API}/evaluations", headers=sup2)).json()["total"] == 0
    assert (await client.get(f"{API}/evaluations", headers=agent)).json()["total"] == 0

    base = f"{API}/evaluations/{ev['id']}"
    override = f"{base}/scores/disclosure/override"
    r = await client.post(override, headers=agent, json={"result": "met", "reason": "Heard it"})
    assert r.status_code == 403  # agents can't review
    r = await client.post(f"{base}/finalize", headers=sup1, json={})
    assert (r.status_code, r.json()["error"]["code"]) == (409, "undecided_criteria")
    for bad in (
        {"result": "met", "reason": ""},  # a reason is required
        {"result": "partially_met", "points": 2, "reason": "Half read"},  # yes/no criterion
        {"result": "na", "reason": "Not needed"},  # N/A not allowed here
        {"result": "insufficient_evidence", "reason": "Unsure"},
    ):
        r = await client.post(override, headers=sup1, json=bad)
        assert r.status_code == 422, (bad, r.text)
    r = await client.post(
        f"{base}/scores/solved/override",
        headers=sup1,
        json={"result": "met", "points": 11, "reason": "x" * 5},
    )
    assert (r.status_code, r.json()["error"]["code"]) == (422, "invalid_score")

    # The disclosure wasn't read: a critical failure caps the score at 50%.
    r = await client.post(
        override,
        headers=sup1,
        json={"result": "not_met", "reason": "No disclosure anywhere in the call"},
    )
    reviewed = r.json()
    assert r.status_code == 200, r.text
    assert (reviewed["status"], reviewed["needs_review"]) == ("in_review", False)
    assert (reviewed["final_percent"], reviewed["final_critical_failed"]) == ("50.00", True)
    assert (reviewed["ai_percent"], reviewed["ai_critical_failed"]) == ("73.33", False)  # kept
    disclosure = next(s for s in reviewed["scores"] if s["criterion_key"] == "disclosure")
    assert (disclosure["ai_result"], disclosure["final_result"], disclosure["overridden"]) == (
        "insufficient_evidence",
        "not_met",
        True,
    )
    assert reviewed["history"][0] | {"created_at": None} == {
        "action": "override",
        "criterion_key": "disclosure",
        "before": {"result": "insufficient_evidence", "points": None},
        "after": {"result": "not_met", "points": "0"},
        "reason": "No disclosure anywhere in the call",
        "actor": "Sup1",
        "created_at": None,
    }

    # Once a person has worked on it, the AI doesn't overwrite it.
    for path in ("analysis/retry", "evaluation/retry", "transcription/retry"):
        r = await client.post(f"{API}/calls/{call_id}/{path}", headers=admin)
        assert r.json()["error"]["code"] in ("evaluation_reviewed", "not_reprocessable"), path
    assert (await client.post(f"{API}/calls/{call_id}/evaluation/retry", headers=admin)).json()[
        "error"
    ]["code"] == "evaluation_reviewed"
    call = await detail(client, org, call_id)
    assert (call["can_reanalyze"], call["can_reevaluate"]) == (False, False)

    final = (await client.post(f"{base}/finalize", headers=sup1, json={"note": "Coached"})).json()
    assert (final["status"], final["reviewed_by"], final["can_review"]) == (
        "finalized",
        "Sup1",
        False,
    )
    assert final["finalized_at"] is not None
    r = await client.post(override, headers=sup1, json={"result": "met", "reason": "Changed mind"})
    assert r.json()["error"]["code"] == "evaluation_final"

    # The agent now sees the finalized evaluation of their own call.
    mine = (await client.get(f"{API}/calls/{call_id}/evaluation", headers=agent)).json()
    assert (mine["final_percent"], mine["can_review"], mine["can_reopen"]) == (
        "50.00",
        False,
        False,
    )
    assert (await client.get(f"{API}/evaluations", headers=agent)).json()["total"] == 1

    # Reopening is for organization admins, with a reason.
    r = await client.post(f"{base}/reopen", headers=sup1, json={"reason": "Disputed"})
    assert r.status_code == 403
    r = await client.post(f"{base}/reopen", headers=admin, json={"reason": "Agent disputed it"})
    assert (r.json()["status"], r.json()["finalized_at"]) == ("in_review", None)
    assert [h["action"] for h in r.json()["history"]] == ["override", "finalize", "reopen"]
    assert (await client.get(f"{API}/calls/{call_id}/evaluation", headers=agent)).status_code == 404

    async with owner_engine.connect() as conn:
        actions = (
            (
                await conn.execute(
                    text(
                        "SELECT action FROM audit_logs WHERE action LIKE 'evaluation.%' "
                        "OR action = 'call.evaluated' ORDER BY created_at"
                    )
                )
            )
            .scalars()
            .all()
        )
    assert actions == [
        "call.evaluated",
        "evaluation.overridden",
        "evaluation.finalized",
        "evaluation.reopened",
    ]


async def test_calls_wait_for_a_default_scorecard(
    client: AsyncClient,
    app: FastAPI,
    settings: Settings,
    storage: Any,
    org: dict[str, Any],
    owner_engine: AsyncEngine,
) -> None:
    await set_analysis(client, org["root"], MOCK)
    call_id = await new_call(client, org, 500)
    call = await detail(client, org, call_id)
    assert (call["status"], call["has_evaluation"]) == ("analyzed", False)
    assert "evaluate_call" not in [k for k, *_ in await jobs(owner_engine, call_id)]
    r = await client.post(f"{API}/calls/{call_id}/evaluation/retry", headers=org["admin"].headers)
    assert r.json()["error"]["code"] == "qa_not_configured"

    ctx = sweep_ctx(app, settings, storage)
    assert await maintenance.queue_waiting_evaluations(ctx) == {"queued": 0}
    await scorecard(client, org["admin"])
    assert await maintenance.queue_waiting_evaluations(ctx) == {"queued": 1}
    assert (await detail(client, org, call_id))["status"] == "completed"
    assert await maintenance.queue_waiting_evaluations(ctx) == {"queued": 0}

    ev = (
        await client.get(f"{API}/calls/{call_id}/evaluation", headers=org["admin"].headers)
    ).json()
    # The mock model is test data and never produces supported judgements.
    assert ev["is_test_data"] is True
    assert ev["needs_review"] is True
    assert all(s["evidence"] == [] for s in ev["scores"])
    assert {s["final_result"] for s in ev["scores"]} <= {"insufficient_evidence", "not_met"}


async def test_an_unusable_answer_fails_the_evaluation_not_the_call(
    client: AsyncClient,
    org: dict[str, Any],
    chat: type[_Chat],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin = org["admin"].headers
    await scorecard(client, org["admin"])
    await set_analysis(client, org["root"], local_profile(chat, monkeypatch))
    wrong = json.dumps({"criteria": {"greeting": {"result": "partially_met"}}})
    chat.replies = [(200, json.dumps(answer())), (200, wrong), (200, "still not right")]
    call_id = await new_call(client, org, 600)
    call = await detail(client, org, call_id)
    assert (call["status"], call["failure_code"], call["has_evaluation"]) == (
        "analyzed",
        "evaluation_invalid_output",
        False,
    )
    assert call["has_insights"] is True  # the analysis is kept
    assert call["can_reevaluate"] is True

    chat.replies = [
        (
            200,
            scored(
                disclosure={
                    "result": "met",
                    "points": 0,
                    "explanation": "ok",
                    "evidence": [{"segment": 0, "quote": "Test transcript 1"}],
                }
            ),
        )
    ]
    r = await client.post(f"{API}/calls/{call_id}/evaluation/retry", headers=admin)
    assert r.status_code == 200, r.text
    call = await detail(client, org, call_id)
    assert (call["status"], call["failure_code"]) == ("completed", None)
    first = (await client.get(f"{API}/calls/{call_id}/evaluation", headers=admin)).json()
    assert (first["final_percent"], first["needs_review"]) == ("80.00", False)

    # Scoring again replaces the AI-only evaluation (same record, new scores).
    chat.replies = [(200, scored())]
    await client.post(f"{API}/calls/{call_id}/evaluation/retry", headers=admin)
    again = (await client.get(f"{API}/calls/{call_id}/evaluation", headers=admin)).json()
    assert again["id"] == first["id"]
    assert (again["final_percent"], again["needs_review"]) == ("73.33", True)

    # Re-analysing a completed call scores it again afterwards.
    chat.replies = [(200, json.dumps(answer())), (200, scored())]
    r = await client.post(f"{API}/calls/{call_id}/analysis/retry", headers=admin)
    assert r.status_code == 200, r.text
    assert (await detail(client, org, call_id))["status"] == "completed"
