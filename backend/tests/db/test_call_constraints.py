"""Calls and recordings at the database level (run as the owner, so RLS can't help).

Proves the database itself refuses cross-tenant links and a second verified copy of the same
audio, and that the runtime role sees only its own organization's calls.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.tenancy import TenantContext, tenant_session
from app.models import Call, ProcessingJob, Recording

Sessions = async_sessionmaker[AsyncSession]


async def _add(sessions: Sessions, *objs: Any) -> None:
    async with sessions() as s, s.begin():
        s.add_all(objs)


def _call(org_id: uuid.UUID, agent_id: uuid.UUID, **extra: Any) -> Call:
    return Call(
        organization_id=org_id,
        agent_id=agent_id,
        uploaded_by_id=extra.pop("uploaded_by_id", agent_id),
        direction=extra.pop("direction", "inbound"),
        consent_confirmed=True,
        consent_confirmed_by_id=extra.pop("consent_confirmed_by_id", agent_id),
        consent_confirmed_at=datetime.now(UTC),
        consent_statement_version="v1",
        **extra,
    )


def _recording(org_id: uuid.UUID, call_id: uuid.UUID, **extra: Any) -> Recording:
    rid = uuid.uuid4()
    return Recording(
        id=rid,
        organization_id=org_id,
        call_id=call_id,
        storage_key=f"org/{org_id}/recordings/{rid}.wav",
        upload_key=f"org/{org_id}/uploads/{rid}.wav",
        original_filename="a.wav",
        file_extension="wav",
        content_type="audio/wav",
        declared_size_bytes=100,
        upload_expires_at=datetime.now(UTC) + timedelta(hours=1),
        **extra,
    )


async def test_calls_cannot_reference_another_organizations_people(
    owner_sessions: Sessions, make_org: Any, make_user: Any
) -> None:
    a, b = await make_org("A"), await make_org("B")
    agent_a, user_b = await make_user(a), await make_user(b)
    for field, constraint in (
        ("agent_id", "fk_calls_agent_same_org"),
        ("uploaded_by_id", "fk_calls_uploader_same_org"),
        ("consent_confirmed_by_id", "fk_calls_consent_by_same_org"),
    ):
        values = {"agent_id": agent_a.id, field: user_b.id}
        agent = values.pop("agent_id")
        with pytest.raises(IntegrityError, match=constraint):
            await _add(owner_sessions, _call(a.id, agent, **values))


async def test_recordings_and_jobs_belong_to_their_calls_organization(
    owner_sessions: Sessions, make_org: Any, make_user: Any
) -> None:
    a, b = await make_org("A"), await make_org("B")
    call_a = _call(a.id, (await make_user(a)).id)
    await _add(owner_sessions, call_a)
    with pytest.raises(IntegrityError, match="fk_recordings_call_same_org"):
        await _add(owner_sessions, _recording(b.id, call_a.id))
    with pytest.raises(IntegrityError, match="fk_processing_jobs_call_same_org"):
        await _add(
            owner_sessions,
            ProcessingJob(
                organization_id=b.id,
                call_id=call_a.id,
                kind="validate_recording",
                idempotency_key=f"x:{uuid.uuid4()}",
            ),
        )


async def test_one_verified_copy_of_the_same_audio_per_organization(
    owner_sessions: Sessions, make_org: Any, make_user: Any
) -> None:
    a, b = await make_org("A"), await make_org("B")
    agent_a, agent_b = await make_user(a), await make_user(b)
    digest = "ab" * 32
    calls = [_call(a.id, agent_a.id), _call(a.id, agent_a.id), _call(b.id, agent_b.id)]
    await _add(owner_sessions, *calls)
    await _add(owner_sessions, _recording(a.id, calls[0].id, status="verified", sha256=digest))
    with pytest.raises(IntegrityError, match="uq_recordings_org_sha256_verified"):
        await _add(owner_sessions, _recording(a.id, calls[1].id, status="verified", sha256=digest))
    # A rejected copy may carry the same hash; another organization may hold the same audio.
    await _add(owner_sessions, _recording(a.id, calls[1].id, status="rejected", sha256=digest))
    await _add(owner_sessions, _recording(b.id, calls[2].id, status="verified", sha256=digest))


async def test_call_constraints(owner_sessions: Sessions, make_org: Any, make_user: Any) -> None:
    a = await make_org("A")
    agent = (await make_user(a)).id
    for bad, name in (
        ({"direction": "sideways"}, "ck_calls_direction"),
        ({"status": "done"}, "ck_calls_status"),
        ({"tags": [f"t{n}" for n in range(21)]}, "ck_calls_tags_count"),
    ):
        with pytest.raises(IntegrityError, match=name):
            await _add(owner_sessions, _call(a.id, agent, **bad))
    await _add(owner_sessions, _call(a.id, agent, external_id="TKT-1"))
    with pytest.raises(IntegrityError, match="uq_calls_org_external_id"):
        await _add(owner_sessions, _call(a.id, agent, external_id="TKT-1"))
    call = _call(a.id, agent)
    await _add(owner_sessions, call)
    with pytest.raises(IntegrityError, match="ck_recordings_sha256_hex"):
        await _add(owner_sessions, _recording(a.id, call.id, sha256="not-a-hash"))


async def test_runtime_role_sees_only_its_organizations_calls(
    app_sessions: Sessions, owner_sessions: Sessions, make_org: Any, make_user: Any
) -> None:
    a, b = await make_org("A"), await make_org("B")
    call_b = _call(b.id, (await make_user(b)).id)
    await _add(owner_sessions, call_b)
    await _add(owner_sessions, _recording(b.id, call_b.id))
    async with tenant_session(app_sessions, TenantContext.for_tenant(a.id)) as s:
        assert (await s.scalars(select(Call))).all() == []
        assert (await s.scalars(select(Recording))).all() == []
        assert await s.get(Call, call_b.id) is None
        # Writing a row for another organization is refused by the policy's WITH CHECK.
        s.add(_call(b.id, call_b.agent_id))
        with pytest.raises(Exception, match="row-level security"):
            await s.flush()
