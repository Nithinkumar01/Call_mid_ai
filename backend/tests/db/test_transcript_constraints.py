"""Transcripts and platform settings at the database level."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.tenancy import TenantContext, tenant_session
from app.models import Call, PlatformSetting, Transcript, TranscriptSegment

Sessions = async_sessionmaker[AsyncSession]


async def _add(sessions: Sessions, *objs: Any) -> None:
    async with sessions() as s, s.begin():
        s.add_all(objs)


def _call(org_id: uuid.UUID, user_id: uuid.UUID) -> Call:
    return Call(
        organization_id=org_id,
        agent_id=user_id,
        uploaded_by_id=user_id,
        direction="inbound",
        consent_confirmed=True,
        consent_confirmed_by_id=user_id,
        consent_confirmed_at=datetime.now(UTC),
        consent_statement_version="v1",
    )


def _transcript(org_id: uuid.UUID, call_id: uuid.UUID) -> Transcript:
    return Transcript(
        organization_id=org_id,
        call_id=call_id,
        provider="test",
        model="m",
        profile="p",
        speaker_source="none",
        full_text="x",
        word_count=1,
        audio_seconds=Decimal(1),
    )


async def test_transcripts_and_segments_stay_in_their_organization(
    owner_sessions: Sessions, make_org: Any, make_user: Any
) -> None:
    a, b = await make_org("A"), await make_org("B")
    call_a = _call(a.id, (await make_user(a)).id)
    await _add(owner_sessions, call_a)
    with pytest.raises(IntegrityError, match="fk_transcripts_call_same_org"):
        await _add(owner_sessions, _transcript(b.id, call_a.id))
    t = _transcript(a.id, call_a.id)
    await _add(owner_sessions, t)
    with pytest.raises(IntegrityError, match="fk_transcript_segments_transcript_same_org"):
        await _add(
            owner_sessions,
            TranscriptSegment(
                organization_id=b.id,
                transcript_id=t.id,
                idx=0,
                start_ms=0,
                end_ms=1,
                speaker="agent",
                text="x",
            ),
        )
    with pytest.raises(IntegrityError, match="ck_transcript_segments_times"):
        await _add(
            owner_sessions,
            TranscriptSegment(
                organization_id=a.id,
                transcript_id=t.id,
                idx=0,
                start_ms=5,
                end_ms=1,
                speaker="agent",
                text="x",
            ),
        )
    with pytest.raises(IntegrityError, match="uq_transcripts_call_id"):
        await _add(owner_sessions, _transcript(a.id, call_a.id))


async def test_runtime_role_sees_only_its_transcripts(
    app_sessions: Sessions, owner_sessions: Sessions, make_org: Any, make_user: Any
) -> None:
    a, b = await make_org("A"), await make_org("B")
    call_b = _call(b.id, (await make_user(b)).id)
    await _add(owner_sessions, call_b)
    await _add(owner_sessions, _transcript(b.id, call_b.id))
    async with tenant_session(app_sessions, TenantContext.for_tenant(a.id)) as s:
        assert (await s.scalars(select(Transcript))).all() == []
        assert (await s.scalars(select(TranscriptSegment))).all() == []


async def test_platform_settings_are_readable_but_only_platform_can_write(
    app_sessions: Sessions, owner_sessions: Sessions, make_org: Any
) -> None:
    a = await make_org("A")
    await _add(owner_sessions, PlatformSetting(key="transcription", value={"profiles": []}))
    async with tenant_session(app_sessions, TenantContext.for_tenant(a.id)) as s:
        assert await s.get(PlatformSetting, "transcription") is not None  # workers read it
        # A tenant session can't change it: RLS hides the row from UPDATE …
        result = await s.execute(
            text(
                "UPDATE platform_settings SET value = '{\"hacked\": true}' "
                "WHERE key = 'transcription'"
            )
        )
        assert result.rowcount == 0  # type: ignore[attr-defined]
        await s.rollback()
    async with tenant_session(app_sessions, TenantContext.for_tenant(a.id)) as s:
        s.add(PlatformSetting(key="evil", value={}))  # … and refuses INSERT outright
        with pytest.raises(Exception, match="row-level security"):
            await s.flush()
    async with tenant_session(app_sessions, TenantContext.for_platform_admin()) as s:
        row = await s.get(PlatformSetting, "transcription")
        assert row is not None
        row.value = {"profiles": [], "active_profile": None}
        await s.commit()
