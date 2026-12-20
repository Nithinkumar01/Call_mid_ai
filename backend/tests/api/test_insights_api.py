"""Phase 7.10: reading AI insights through the API (scope, privacy of costs, list fields).

Insights are produced here by the real analyzer and stored with ``store_insight`` on a call
that went through the real pipeline (upload, validation, transcription with the test provider);
running analysis automatically after transcription is task 7.11.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select

from app.cli import _create_platform_admin
from app.core.config import Settings
from app.core.tenancy import TenantContext, tenant_session
from app.models import Call, Transcript, TranscriptSegment
from app.schemas.ai import AnalysisProfile
from app.services.analysis.analyzer import analyze_transcript, store_insight
from app.services.analysis.transcript import SegmentLine
from tests.api.conftest import (
    API,
    STRONG_PASSWORD,
    Account,
    Mailpit,
    invite_member,
    login,
    register,
    upload_call,
)
from tests.api.test_transcription import TEST_PROFILE, configure
from tests.media import wav_bytes
from tests.unit.test_sentiment_analysis import ScriptedProvider, answer

PROFILE = AnalysisProfile.model_validate(
    {
        "name": "scripted",
        "label": "Scripted",
        "provider": "test",
        "input_price_per_million": "2",
        "output_price_per_million": "8",
    }
)


@pytest.fixture(autouse=True)
def _bucket(storage: Any) -> None:
    """These tests upload real audio to the test bucket."""


@pytest.fixture
async def org(client: AsyncClient, settings: Settings, mailpit: Mailpit) -> dict[str, Any]:
    assert await _create_platform_admin("root@callmind.example.com", "Root", STRONG_PASSWORD) == 0
    root = await login(client, settings, "root@callmind.example.com")
    await configure(client, root, TEST_PROFILE, active="dev-test")
    admin = await register(client, settings)
    ravi_id, ravi = await invite_member(client, settings, mailpit, admin, "ravi@acme.example.com")
    priya_id, priya = await invite_member(
        client, settings, mailpit, admin, "priya@acme.example.com"
    )
    return {"admin": admin, "ravi": (ravi_id, ravi), "priya": (priya_id, priya)}


async def transcribed_call(client: AsyncClient, admin: Account, agent_id: str, tone: int) -> str:
    r = await upload_call(client, admin, agent_id, wav_bytes(11.0, tone=tone))
    call_id: str = r.json()["id"]
    assert (await client.get(f"{API}/calls/{call_id}", headers=admin.headers)).json()[
        "status"
    ] == "transcribed"
    return call_id


async def analyse(app: FastAPI, organization_id: uuid.UUID, call_id: str) -> None:
    """Run the real analyzer on the stored transcript and store the result."""
    async with tenant_session(
        app.state.db_session_factory, TenantContext.for_tenant(organization_id)
    ) as s:
        call = await s.get(Call, uuid.UUID(call_id))
        transcript = await s.scalar(select(Transcript).where(Transcript.call_id == call.id))  # type: ignore[union-attr]
        assert call is not None
        assert transcript is not None
        segments = await s.scalars(
            select(TranscriptSegment).where(TranscriptSegment.transcript_id == transcript.id)
        )
        lines = [SegmentLine(x.idx, x.speaker, x.start_ms, x.text, x.end_ms) for x in segments]
        # The test provider's lines read "[Test transcript N — not real speech]"; quote one.
        content = answer(
            intent={"secondary": []}, evidence=[{"segment": 1, "quote": "Test transcript 2"}]
        )
        outcome = await analyze_transcript(lines, PROFILE, ScriptedProvider(content))
        await store_insight(
            s,
            call=call,
            transcript=transcript,
            outcome=outcome,
            profile=PROFILE,
            provider_name="scripted",
        )
        await s.commit()


async def test_insights_are_readable_within_scope(
    client: AsyncClient, app: FastAPI, org: dict[str, Any]
) -> None:
    admin = org["admin"]
    ravi_id, ravi = org["ravi"]
    _, priya = org["priya"]
    call_id = await transcribed_call(client, admin, ravi_id, tone=440)
    r = await client.get(f"{API}/calls/{call_id}/insights", headers=admin.headers)
    assert (r.status_code, r.json()["error"]["code"]) == (404, "no_insights")
    assert (await client.get(f"{API}/calls/{call_id}", headers=admin.headers)).json()[
        "has_insights"
    ] is False

    await analyse(app, admin.organization_id, call_id)

    as_admin = (await client.get(f"{API}/calls/{call_id}/insights", headers=admin.headers)).json()
    assert set(as_admin["result"]) >= {
        "summary",
        "sentiment",
        "intent",
        "outcome",
        "agent",
        "tracked_phrases",
    }
    assert as_admin["prompt_version"].startswith("2026-12-v")
    assert as_admin["is_test_data"] is False
    assert as_admin["input_tokens"] == 2_000
    # 2,000 * $2/M + 300 * $8/M = $0.0064
    assert as_admin["estimated_cost_usd"] == "0.0064"
    sentiment_evidence = as_admin["result"]["sentiment"]["evidence"]
    assert [(e["segment"], e["start_ms"]) for e in sentiment_evidence] == [(1, 5000)]

    # The agent sees the analysis of their own call, without usage or cost.
    as_agent = (await client.get(f"{API}/calls/{call_id}/insights", headers=ravi.headers)).json()
    assert as_agent["result"] == as_admin["result"]
    assert (
        as_agent["input_tokens"],
        as_agent["output_tokens"],
        as_agent["estimated_cost_usd"],
    ) == (None, None, None)
    # Another agent can't see it at all.
    r = await client.get(f"{API}/calls/{call_id}/insights", headers=priya.headers)
    assert r.status_code == 404


async def test_list_and_detail_show_the_insight(
    client: AsyncClient, app: FastAPI, org: dict[str, Any]
) -> None:
    admin = org["admin"]
    ravi_id, _ = org["ravi"]
    analysed = await transcribed_call(client, admin, ravi_id, tone=500)
    plain = await transcribed_call(client, admin, ravi_id, tone=600)
    await analyse(app, admin.organization_id, analysed)

    items = {
        c["id"]: c
        for c in (await client.get(f"{API}/calls", headers=admin.headers)).json()["items"]
    }
    brief = items[analysed]["insight"]
    assert brief["summary_short"].startswith("Customer upset")
    assert (brief["customer_sentiment"], brief["intent"], brief["is_test_data"]) == (
        "mixed",
        "billing",
        False,
    )
    assert items[plain]["insight"] is None
    detail = (await client.get(f"{API}/calls/{analysed}", headers=admin.headers)).json()
    assert detail["has_insights"] is True
    assert detail["insight"]["intent"] == "billing"
    # Searching and filtering still work with the join.
    r = await client.get(f"{API}/calls", headers=admin.headers, params={"q": "Ravi"})
    assert r.json()["total"] == 2
