"""ai_insights at the database level (run as the owner, so RLS can't help)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.tenancy import TenantContext, tenant_session
from app.models import AIInsight, Call, Transcript

Sessions = async_sessionmaker[AsyncSession]


async def _add(sessions: Sessions, *objs: Any) -> None:
    async with sessions() as s, s.begin():
        s.add_all(objs)


async def _call_with_transcript(
    sessions: Sessions, org_id: uuid.UUID, user_id: uuid.UUID
) -> tuple[Call, Transcript]:
    call = Call(
        organization_id=org_id,
        agent_id=user_id,
        uploaded_by_id=user_id,
        direction="inbound",
        consent_confirmed=True,
        consent_confirmed_by_id=user_id,
        consent_confirmed_at=datetime.now(UTC),
        consent_statement_version="v1",
    )
    await _add(sessions, call)
    transcript = Transcript(
        organization_id=org_id,
        call_id=call.id,
        provider="test",
        model="m",
        profile="p",
        speaker_source="none",
        full_text="x",
        word_count=1,
        audio_seconds=Decimal(1),
    )
    await _add(sessions, transcript)
    return call, transcript


def _insight(
    org_id: uuid.UUID, call_id: uuid.UUID, transcript_id: uuid.UUID, **extra: Any
) -> AIInsight:
    return AIInsight(
        organization_id=org_id,
        call_id=call_id,
        transcript_id=transcript_id,
        provider="test",
        model="test-analyzer",
        profile="dev-mock",
        prompt_version="v1",
        **extra,
    )


async def test_insights_stay_in_their_organization(
    owner_sessions: Sessions, make_org: Any, make_user: Any
) -> None:
    a, b = await make_org("A"), await make_org("B")
    call_a, transcript_a = await _call_with_transcript(
        owner_sessions, a.id, (await make_user(a)).id
    )
    _call_b, transcript_b = await _call_with_transcript(
        owner_sessions, b.id, (await make_user(b)).id
    )
    with pytest.raises(IntegrityError, match="fk_ai_insights_call_same_org"):
        await _add(owner_sessions, _insight(b.id, call_a.id, transcript_b.id))
    with pytest.raises(IntegrityError, match="fk_ai_insights_transcript_same_org"):
        await _add(owner_sessions, _insight(a.id, call_a.id, transcript_b.id))
    await _add(owner_sessions, _insight(a.id, call_a.id, transcript_a.id))
    with pytest.raises(IntegrityError, match="uq_ai_insights_call_id"):
        await _add(owner_sessions, _insight(a.id, call_a.id, transcript_a.id))


@pytest.mark.parametrize(
    ("values", "constraint"),
    [
        ({"customer_sentiment": "furious"}, "ck_ai_insights_customer_sentiment"),
        ({"resolution_status": "maybe"}, "ck_ai_insights_resolution_status"),
        ({"sentiment_score": Decimal("1.5")}, "ck_ai_insights_sentiment_score"),
        ({"keywords": [f"k{i}" for i in range(51)]}, "ck_ai_insights_keywords_count"),
        ({"input_tokens": -1}, "ck_ai_insights_tokens"),
    ],
)
async def test_insight_constraints(
    owner_sessions: Sessions, make_org: Any, make_user: Any, values: dict[str, Any], constraint: str
) -> None:
    a = await make_org("A")
    call, transcript = await _call_with_transcript(owner_sessions, a.id, (await make_user(a)).id)
    with pytest.raises(IntegrityError, match=constraint):
        await _add(owner_sessions, _insight(a.id, call.id, transcript.id, **values))


async def test_insights_are_deleted_with_their_transcript(
    owner_sessions: Sessions, make_org: Any, make_user: Any
) -> None:
    """Insights quote transcript text: transcript retention removes them too."""
    a = await make_org("A")
    call, transcript = await _call_with_transcript(owner_sessions, a.id, (await make_user(a)).id)
    await _add(
        owner_sessions, _insight(a.id, call.id, transcript.id, customer_sentiment="negative")
    )
    async with owner_sessions() as s, s.begin():
        await s.execute(delete(Transcript).where(Transcript.id == transcript.id))
    async with owner_sessions() as s:
        assert (await s.scalars(select(AIInsight).where(AIInsight.call_id == call.id))).all() == []
        assert await s.get(Call, call.id) is not None  # the call itself stays


async def test_runtime_role_sees_only_its_insights(
    app_sessions: Sessions, owner_sessions: Sessions, make_org: Any, make_user: Any
) -> None:
    a, b = await make_org("A"), await make_org("B")
    call_b, transcript_b = await _call_with_transcript(
        owner_sessions, b.id, (await make_user(b)).id
    )
    await _add(owner_sessions, _insight(b.id, call_b.id, transcript_b.id))
    async with tenant_session(app_sessions, TenantContext.for_tenant(a.id)) as s:
        assert (await s.scalars(select(AIInsight))).all() == []
        s.add(_insight(b.id, call_b.id, transcript_b.id))
        with pytest.raises(Exception, match="row-level security"):
            await s.flush()
