"""Phase 7.5: storing an analysis through the runtime role (RLS in force)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.tenancy import TenantContext, tenant_session
from app.integrations.llm.mock import MockLLMProvider
from app.models import AIInsight, Call, Transcript
from app.schemas.ai import AnalysisProfile
from app.services.analysis.analyzer import analyze_transcript, store_insight
from app.services.analysis.prompt import PROMPT_VERSION
from tests.unit.test_sentiment_analysis import LINES, ScriptedProvider, answer

Sessions = async_sessionmaker[AsyncSession]
PROFILE = AnalysisProfile.model_validate(
    {
        "name": "dev-mock",
        "label": "Mock",
        "provider": "test",
        "input_price_per_million": "1",
        "output_price_per_million": "4",
    }
)


async def _call_and_transcript(
    owner_sessions: Sessions, make_org: Any, make_user: Any
) -> tuple[Any, Call, Transcript]:
    org = await make_org("A")
    user = await make_user(org)
    async with owner_sessions() as s, s.begin():
        call = Call(
            organization_id=org.id,
            agent_id=user.id,
            uploaded_by_id=user.id,
            direction="inbound",
            status="transcribed",
            consent_confirmed=True,
            consent_confirmed_by_id=user.id,
            consent_confirmed_at=datetime.now(UTC),
            consent_statement_version="v1",
        )
        s.add(call)
        await s.flush()
        transcript = Transcript(
            organization_id=org.id,
            call_id=call.id,
            provider="test",
            model="m",
            profile="p",
            speaker_source="channel",
            full_text="x",
            word_count=1,
            audio_seconds=Decimal(20),
        )
        s.add(transcript)
    return org, call, transcript


async def test_store_and_replace_an_analysis(
    app_sessions: Sessions, owner_sessions: Sessions, make_org: Any, make_user: Any
) -> None:
    org, call, transcript = await _call_and_transcript(owner_sessions, make_org, make_user)
    first = await analyze_transcript(LINES, PROFILE, ScriptedProvider(answer()))
    async with tenant_session(app_sessions, TenantContext.for_tenant(org.id)) as s:
        await store_insight(
            s,
            call=call,
            transcript=transcript,
            outcome=first,
            profile=PROFILE,
            provider_name="scripted",
        )
        await s.commit()

    second = await analyze_transcript(LINES, PROFILE, MockLLMProvider())
    async with tenant_session(app_sessions, TenantContext.for_tenant(org.id)) as s:
        await store_insight(
            s,
            call=call,
            transcript=transcript,
            outcome=second,
            profile=PROFILE,
            provider_name="test",
        )
        await s.commit()

    async with tenant_session(app_sessions, TenantContext.for_tenant(org.id)) as s:
        rows = (await s.scalars(select(AIInsight).where(AIInsight.call_id == call.id))).all()
    assert len(rows) == 1  # re-analysis replaces, never duplicates
    insight = rows[0]
    assert insight.is_test_data is True
    assert (insight.provider, insight.model, insight.profile) == (
        "test",
        "test-analyzer",
        "dev-mock",
    )
    assert insight.prompt_version == PROMPT_VERSION
    assert insight.sentiment_score == Decimal("0.000")
    assert insight.customer_sentiment in ("positive", "neutral", "negative", "mixed")
    assert insight.result["sentiment"]["evidence"] == []  # mock evidence is never verified
    assert insight.input_tokens > 0
    assert insight.cost_usd_micros is not None


async def test_stored_result_contains_only_verified_evidence(
    app_sessions: Sessions, owner_sessions: Sessions, make_org: Any, make_user: Any
) -> None:
    org, call, transcript = await _call_and_transcript(owner_sessions, make_org, make_user)
    outcome = await analyze_transcript(
        LINES,
        PROFILE,
        ScriptedProvider(
            answer(
                overall="negative",
                score=-0.7,
                evidence=[
                    {"segment": 1, "quote": "I am really upset"},
                    {"segment": 2, "quote": "I'm sorry"},
                ],
            )
        ),
    )
    async with tenant_session(app_sessions, TenantContext.for_tenant(org.id)) as s:
        await store_insight(
            s,
            call=call,
            transcript=transcript,
            outcome=outcome,
            profile=PROFILE,
            provider_name="scripted",
        )
        await s.commit()
    async with owner_sessions() as s:
        insight = (await s.scalars(select(AIInsight).where(AIInsight.call_id == call.id))).one()
    assert (insight.customer_sentiment, insight.sentiment_score) == ("negative", Decimal("-0.700"))
    assert insight.intent == "billing"
    assert insight.keywords == ["bill", "credit", "wrong bill"]
    assert [e["segment"] for e in insight.result["sentiment"]["evidence"]] == [1]
    assert insight.result["dropped_evidence"] == [
        {"section": "sentiment", "segment": 2, "quote": "I'm sorry", "reason": "wrong_speaker"}
    ]
    # 2 sentiment + 1 intent + 2 summary refs + 1 action ref + 1 complaint + 1 agent; 1 dropped
    assert (insight.evidence_checked, insight.evidence_dropped) == (8, 1)
    assert (insight.resolution_status, insight.follow_up_required) == ("resolved", True)
    assert insight.escalation_detected is False
    assert insight.cost_usd_micros == 3_200
