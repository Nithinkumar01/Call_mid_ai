"""Phase 9: notifications in the database (constraints as the owner, RLS as the runtime role)."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.tenancy import TenantContext, tenant_session
from app.models import Notification
from tests.db.test_insight_constraints import _add

Sessions = async_sessionmaker[AsyncSession]


def _note(org_id: uuid.UUID, user_id: uuid.UUID, **extra: Any) -> Notification:
    values: dict[str, Any] = {
        "type": "call_processed",
        "title": "Ready",
        "body": "A call is ready.",
        "dedupe_key": "k",
    }
    values.update(extra)
    return Notification(organization_id=org_id, user_id=user_id, **values)


async def test_notification_constraints(
    owner_sessions: Sessions, make_org: Any, make_user: Any
) -> None:
    a, b = await make_org("A"), await make_org("B")
    alice, bob = await make_user(a), await make_user(b)
    await _add(owner_sessions, _note(a.id, alice.id))
    for bad in (
        _note(a.id, alice.id),  # same event twice for one person
        _note(a.id, bob.id, dedupe_key="other"),  # a recipient from another organization
        _note(a.id, alice.id, dedupe_key="t", type="bogus"),
        _note(a.id, alice.id, dedupe_key="e", email_status="maybe"),
    ):
        with pytest.raises(IntegrityError):
            await _add(owner_sessions, bad)
    await _add(owner_sessions, _note(a.id, (await make_user(a)).id))  # same key, another person


async def test_runtime_role_sees_only_its_notifications(
    app_sessions: Sessions, owner_sessions: Sessions, make_org: Any, make_user: Any
) -> None:
    a, b = await make_org("A"), await make_org("B")
    bob = await make_user(b)
    await _add(owner_sessions, _note(b.id, bob.id))
    async with tenant_session(app_sessions, TenantContext.for_tenant(a.id)) as s:
        assert (await s.scalars(select(Notification))).all() == []
        s.add(_note(b.id, bob.id, dedupe_key="planted"))
        with pytest.raises(Exception, match="row-level security"):
            await s.flush()
    async with tenant_session(app_sessions, TenantContext.for_tenant(b.id)) as s:
        assert len((await s.scalars(select(Notification))).all()) == 1
