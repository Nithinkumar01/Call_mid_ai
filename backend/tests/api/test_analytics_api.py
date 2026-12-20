"""Phase 9: dashboards checked against seeded data (exit gate: "aggregates checked against
seeded data").

The calls, insights and evaluations are inserted directly (as the owner) with known values, so
every figure below was worked out by hand. The organization's time zone is Asia/Kolkata
(UTC+5:30), which the range edges test.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.cli import _create_platform_admin
from app.core.config import Settings
from app.models import (
    AIInsight,
    Call,
    Evaluation,
    QATemplate,
    QATemplateVersion,
    Transcript,
)
from tests.api.conftest import (
    API,
    STRONG_PASSWORD,
    Account,
    Mailpit,
    invite_member,
    login,
    register,
    set_plan,
)

IST = timezone(timedelta(hours=5, minutes=30))
RANGE = {"date_from": "2026-12-01", "date_to": "2026-12-07"}
Sessions = async_sessionmaker[AsyncSession]


def issues(complaints: int = 0, objections: int = 0) -> list[dict[str, Any]]:
    return [{"kind": "complaint", "description": f"c{i}"} for i in range(complaints)] + [
        {"kind": "objection", "description": f"o{i}"} for i in range(objections)
    ]


class Seeder:
    def __init__(self, sessions: Sessions, org_id: uuid.UUID, admin_id: uuid.UUID) -> None:
        self.sessions, self.org, self.admin = sessions, org_id, admin_id
        self.template: QATemplate | None = None
        self.version: QATemplateVersion | None = None

    async def _template(self, s: AsyncSession) -> tuple[QATemplate, QATemplateVersion]:
        if self.template is None:
            self.template = QATemplate(organization_id=self.org, name="Seeded")
            s.add(self.template)
            await s.flush()
            self.version = QATemplateVersion(
                organization_id=self.org,
                template_id=self.template.id,
                version=1,
                name="Seeded",
                criteria=[{"key": "k", "title": "K", "kind": "yes_no", "max_points": 5}],
                max_score=5,
            )
            s.add(self.version)
            await s.flush()
        assert self.version is not None
        return self.template, self.version

    async def call(
        self,
        agent: str,
        team: str | None,
        when: datetime,
        seconds: int,
        status: str = "completed",
        *,
        direction: str = "inbound",
        language: str = "en",
        insight: dict[str, Any] | None = None,
        evaluation: dict[str, Any] | None = None,
        deleted: bool = False,
        test: bool = False,
    ) -> uuid.UUID:
        async with self.sessions() as s, s.begin():
            call = Call(
                organization_id=self.org,
                agent_id=uuid.UUID(agent),
                team_id=uuid.UUID(team) if team else None,
                uploaded_by_id=self.admin,
                direction=direction,
                language=language,
                started_at=when,
                duration_seconds=Decimal(seconds),
                status=status,
                consent_confirmed=True,
                consent_confirmed_by_id=self.admin,
                consent_confirmed_at=when,
                consent_statement_version="v1",
                deleted_at=when if deleted else None,
            )
            s.add(call)
            await s.flush()
            if insight is None and evaluation is None:
                return call.id
            transcript = Transcript(
                organization_id=self.org,
                call_id=call.id,
                provider="test",
                model="m",
                profile="p",
                speaker_source="none",
                full_text="x",
                word_count=1,
                audio_seconds=Decimal(seconds),
            )
            s.add(transcript)
            await s.flush()
            if insight is not None:
                s.add(
                    AIInsight(
                        organization_id=self.org,
                        call_id=call.id,
                        transcript_id=transcript.id,
                        provider="test",
                        model="m",
                        profile="p",
                        prompt_version="v",
                        is_test_data=test,
                        customer_sentiment=insight["sentiment"],
                        sentiment_score=Decimal(insight["score"]),
                        intent=insight["intent"],
                        escalation_detected=insight.get("escalated", False),
                        result={"outcome": {"issues": insight.get("issues", [])}},
                    )
                )
            if evaluation is not None:
                template, version = await self._template(s)
                finalized = evaluation.get("status") == "finalized"
                s.add(
                    Evaluation(
                        organization_id=self.org,
                        call_id=call.id,
                        template_id=template.id,
                        template_version_id=version.id,
                        transcript_id=transcript.id,
                        provider="test",
                        model="m",
                        profile="p",
                        prompt_version="v",
                        is_test_data=test,
                        status=evaluation.get("status", "ai_completed"),
                        finalized_at=when if finalized else None,
                        final_percent=Decimal(evaluation["percent"]),
                        final_critical_failed=evaluation.get("critical", False),
                    )
                )
            return call.id


@pytest.fixture
async def world(
    client: AsyncClient, settings: Settings, mailpit: Mailpit, owner_sessions: Sessions
) -> dict[str, Any]:
    admin = await register(client, settings)
    assert admin.organization_id is not None
    await set_plan(settings, admin.organization_id, "growth")
    people: dict[str, tuple[str, Account]] = {}
    for name, role in (
        ("sup1", "supervisor"),
        ("ravi", "agent"),
        ("priya", "agent"),
        ("zed", "agent"),
    ):
        people[name] = await invite_member(
            client, settings, mailpit, admin, f"{name}@acme.example.com", role
        )
    teams = {}
    for team_name, members in (
        ("Alpha", (("sup1", "supervisor"), ("ravi", "agent"), ("priya", "agent"))),
        ("Beta", (("zed", "agent"),)),
    ):
        r = await client.post(f"{API}/teams", headers=admin.headers, json={"name": team_name})
        teams[team_name] = r.json()["id"]
        for person, role in members:
            r = await client.post(
                f"{API}/teams/{teams[team_name]}/members",
                headers=admin.headers,
                json={"user_id": people[person][0], "role": role},
            )
            assert r.status_code == 200, r.text

    seed = Seeder(owner_sessions, admin.organization_id, admin.user_id)
    ravi, priya, zed = (people[n][0] for n in ("ravi", "priya", "zed"))
    alpha, beta = teams["Alpha"], teams["Beta"]
    d = lambda day, hour=10, minute=0: datetime(2026, 12, day, hour, minute, tzinfo=IST)  # noqa: E731
    await seed.call(
        ravi, alpha, d(1), 120,
        insight={"sentiment": "negative", "score": "-0.6", "intent": "billing",
                 "escalated": True, "issues": issues(2)},
        evaluation={"percent": "50", "critical": True},
    )  # fmt: skip
    await seed.call(
        ravi, alpha, d(2), 60, direction="outbound", language="te",
        insight={"sentiment": "positive", "score": "0.8", "intent": "sales",
                 "issues": issues(0, 1)},
        evaluation={"percent": "90", "status": "finalized"},
    )  # fmt: skip
    await seed.call(
        priya, alpha, d(2), 180, "analyzed", language="hi",
        insight={"sentiment": "neutral", "score": "0", "intent": "billing", "issues": issues(1)},
    )  # fmt: skip
    await seed.call(zed, beta, d(3), 240, "failed")
    await seed.call(zed, beta, d(4), 300, "transcribing")
    await seed.call(
        ravi, alpha, d(5), 60, test=True,
        insight={"sentiment": "positive", "score": "1", "intent": "sales"},
        evaluation={"percent": "100"},
    )  # fmt: skip
    # Just inside the range in IST (it's still 30 November in UTC).
    await seed.call(priya, alpha, d(1, 0, 30), 30, "queued")
    # Outside the range, unfinished, deleted: never counted.
    await seed.call(
        ravi, alpha, datetime(2026, 11, 30, 23, 0, tzinfo=IST), 999,
        insight={"sentiment": "negative", "score": "-1", "intent": "billing"},
    )  # fmt: skip
    await seed.call(ravi, alpha, d(8, 0, 0), 999)  # 8 December, 00:00 IST
    await seed.call(ravi, alpha, d(3), 999, "uploading")
    await seed.call(ravi, alpha, d(3), 999, deleted=True)

    # Another organization's call in the same range.
    other = await register(client, settings, org="Other Org", email="admin@other.example.com")
    assert other.organization_id is not None
    await Seeder(owner_sessions, other.organization_id, other.user_id).call(
        str(other.user_id), None, d(2), 600,
        insight={"sentiment": "negative", "score": "-1", "intent": "billing", "escalated": True},
    )  # fmt: skip
    return {
        "admin": admin,
        "other": other,
        "teams": teams,
        **{name: account for name, (_, account) in people.items()},
        "ids": {name: uid for name, (uid, _) in people.items()},
    }


async def get(client: AsyncClient, who: Account, path: str, **params: Any) -> dict[str, Any]:
    r = await client.get(f"{API}/analytics/{path}", headers=who.headers, params={**RANGE, **params})
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


async def test_overview_matches_the_seeded_data(client: AsyncClient, world: dict[str, Any]) -> None:
    o = await get(client, world["admin"], "overview")
    assert o["range"] == {
        "date_from": "2026-12-01",
        "date_to": "2026-12-07",
        "timezone": "Asia/Kolkata",
        "granularity": "day",
    }
    # Calls 1-6 plus the 00:30 IST one: 7. Not the uploading, deleted or out-of-range ones.
    assert o["calls"] == {
        "total": 7,
        "processed": 4,
        "in_progress": 2,
        "failed": 1,
        "total_minutes": "16.5",  # 990 s
        "average_duration_seconds": "141",
    }
    qa = o["qa"]
    assert (qa["evaluations"], qa["finalized"], qa["average_percent"], qa["critical_failures"]) == (
        2,
        1,
        "70.00",
        1,
    )
    assert len(qa["trend"]) == 7
    assert [(p["period"], p["evaluations"], p["average_percent"]) for p in qa["trend"][:3]] == [
        ("2026-12-01", 1, "50.00"),
        ("2026-12-02", 1, "90.00"),
        ("2026-12-03", 0, None),
    ]
    s = o["sentiment"]
    assert s["analysed"] == 3
    assert s["distribution"] == {"positive": 1, "neutral": 1, "negative": 1, "mixed": 0}
    assert s["average_score"] == "0.067"
    assert s["trend"][1] == {
        "period": "2026-12-02",
        "positive": 1,
        "neutral": 1,
        "negative": 0,
        "mixed": 0,
    }
    assert o["intents"] == [{"name": "billing", "count": 2}, {"name": "sales", "count": 1}]
    assert o["complaints_by_reason"] == [{"name": "billing", "count": 3}]
    assert o["objections_by_reason"] == [{"name": "sales", "count": 1}]
    e = o["escalations"]
    assert (e["analysed"], e["escalated"], e["rate_percent"]) == (3, 1, "33.33")
    assert e["trend"][0] == {"period": "2026-12-01", "analysed": 1, "escalated": 1}
    assert o["excluded_test_data"] == {"insights": 1, "evaluations": 1}
    assert o["usage"]["minutes_limit"] is not None  # the growth plan has a minutes limit
    assert o["usage"]["minutes_used"] == "0.0"  # no verified recordings were seeded

    with_test = await get(client, world["admin"], "overview", include_test_data="true")
    assert (with_test["qa"]["evaluations"], with_test["qa"]["average_percent"]) == (3, "80.00")
    assert with_test["sentiment"]["analysed"] == 4
    assert with_test["excluded_test_data"] == {"insights": 0, "evaluations": 0}


async def test_filters(client: AsyncClient, world: dict[str, Any]) -> None:
    admin = world["admin"]
    assert (await get(client, admin, "overview", direction="outbound"))["calls"]["total"] == 1
    assert (await get(client, admin, "overview", language="hi"))["calls"]["total"] == 1
    beta = await get(client, admin, "overview", team_id=world["teams"]["Beta"])
    assert (beta["calls"]["total"], beta["calls"]["failed"], beta["calls"]["in_progress"]) == (
        2,
        1,
        1,
    )
    ravi = await get(client, admin, "overview", agent_id=world["ids"]["ravi"])
    assert ravi["calls"]["total"] == 3
    one_day = await get(client, admin, "overview", date_from="2026-12-02", date_to="2026-12-02")
    assert one_day["calls"]["total"] == 2
    wide = await get(client, admin, "overview", date_from="2026-09-01", date_to="2026-12-07")
    assert wide["range"]["granularity"] == "week"
    assert wide["qa"]["trend"][0]["period"] == "2026-08-31"  # the Monday of 1 September's week
    assert wide["sentiment"]["analysed"] == 4  # now includes the 30 November call
    for bad in (
        {"date_from": "2026-12-07", "date_to": "2026-12-01"},
        {"date_from": "2025-01-01", "date_to": "2026-12-01"},
        {"direction": "sideways"},
    ):
        r = await client.get(f"{API}/analytics/overview", headers=admin.headers, params=bad)
        assert r.status_code == 422, bad


async def test_scope_follows_the_role(client: AsyncClient, world: dict[str, Any]) -> None:
    sup = await get(client, world["sup1"], "overview")
    assert (sup["calls"]["total"], sup["calls"]["failed"]) == (5, 0)  # team Alpha only
    assert sup["usage"] is None  # plan usage is for organization admins
    agent = await get(client, world["ravi"], "overview")
    assert agent["calls"]["total"] == 3
    # Agents count only finalized evaluations (call 2: 90%).
    assert (agent["qa"]["evaluations"], agent["qa"]["average_percent"]) == (1, "90.00")
    board = await get(client, world["ravi"], "agents")
    assert [r["name"] for r in board["rows"]] == ["Ravi"]
    # An agent filtering on someone else gets nothing, not their data.
    other = await get(client, world["ravi"], "overview", agent_id=world["ids"]["priya"])
    assert other["calls"]["total"] == 0
    # Another organization's admin sees only their own call.
    theirs = await get(client, world["other"], "overview")
    assert theirs["calls"]["total"] == 1
    r = await client.get(
        f"{API}/analytics/overview",
        headers=world["admin"].headers,
        params={**RANGE, "organization_id": str(world["other"].organization_id)},
    )
    assert r.status_code == 403


async def test_leaderboard_and_team_comparison(client: AsyncClient, world: dict[str, Any]) -> None:
    board = (await get(client, world["admin"], "agents"))["rows"]
    assert [r["name"] for r in board] == ["Ravi", "Priya", "Zed"]  # scored first, then volume, name
    ravi = board[0]
    assert {k: ravi[k] for k in ravi if k not in ("id",)} == {
        "name": "Ravi",
        "calls": 3,
        "total_minutes": "4.0",
        "evaluations": 2,
        "average_qa_percent": "70.00",
        "critical_failures": 1,
        "analysed": 2,
        "average_sentiment": "0.100",
        "negative_calls": 1,
        "escalations": 1,
    }
    assert (board[1]["calls"], board[1]["total_minutes"], board[1]["average_qa_percent"]) == (
        2,
        "3.5",
        None,
    )
    teams = {r["name"]: r for r in (await get(client, world["admin"], "teams"))["rows"]}
    assert (teams["Alpha"]["calls"], teams["Alpha"]["average_qa_percent"]) == (5, "70.00")
    assert (teams["Beta"]["calls"], teams["Beta"]["analysed"]) == (2, 0)
    sup_teams = (await get(client, world["sup1"], "teams"))["rows"]
    assert [r["name"] for r in sup_teams] == ["Alpha"]


async def test_platform_admins_see_aggregates_only(
    client: AsyncClient, settings: Settings, world: dict[str, Any]
) -> None:
    assert await _create_platform_admin("root@callmind.example.com", "Root", STRONG_PASSWORD) == 0
    root = await login(client, settings, "root@callmind.example.com")
    everyone = await get(client, root, "overview")
    assert everyone["range"]["timezone"] == "UTC"
    assert everyone["calls"]["total"] == 8  # both organizations (UTC edges move none here)
    one = await get(client, root, "overview", organization_id=str(world["admin"].organization_id))
    assert one["calls"]["total"] == 7
    assert one["range"]["timezone"] == "Asia/Kolkata"
    for path in ("agents", "teams"):
        r = await client.get(f"{API}/analytics/{path}", headers=root.headers, params=RANGE)
        assert r.status_code == 403
    r = await client.get(
        f"{API}/analytics/overview",
        headers=root.headers,
        params={"organization_id": str(uuid.uuid4())},
    )
    assert r.status_code == 404


def test_utc_helper_sanity() -> None:
    assert datetime(2026, 12, 1, 0, 30, tzinfo=IST).astimezone(UTC).day == 30
