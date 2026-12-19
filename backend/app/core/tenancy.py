"""Tenant context and its enforcement at the database level.

How isolation works (defense in depth, see ARCHITECTURE.md §4):

1. The tenant is derived on the server from the authenticated user (Phase 3), never from client
   input, and stored in a :class:`TenantContext`.
2. :func:`bind_tenant` attaches the context to a SQLAlchemy session. A ``after_begin`` listener
   then runs ``set_config('app.current_org_id', ..., is_local => true)`` at the start of **every**
   transaction of that session, so the setting can't be forgotten after a commit and can't
   leak to the next user of a pooled connection (it is transaction-local).
3. PostgreSQL RLS policies compare each row's ``organization_id`` to that setting. A session
   without a context gets explicit empty values — and therefore sees zero tenant rows.
4. Repositories additionally filter by organization in SQL (``app.repositories.base``).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from sqlalchemy import event, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Session, SessionTransaction

from app.core.context import organization_id_var, user_id_var

_SESSION_KEY = "tenant_context"
_SET_CONTEXT_SQL = text(
    "SELECT set_config('app.current_org_id', :org, true), "
    "set_config('app.is_platform_admin', :platform, true)"
)


class TenantContextError(RuntimeError):
    """Raised when tenant-scoped code runs without a tenant."""


@dataclass(frozen=True, slots=True)
class TenantContext:
    organization_id: uuid.UUID | None
    user_id: uuid.UUID | None = None
    is_platform_admin: bool = False

    @classmethod
    def for_tenant(
        cls, organization_id: uuid.UUID, user_id: uuid.UUID | None = None
    ) -> TenantContext:
        return cls(organization_id=organization_id, user_id=user_id)

    @classmethod
    def for_platform_admin(cls, user_id: uuid.UUID | None = None) -> TenantContext:
        return cls(organization_id=None, user_id=user_id, is_platform_admin=True)

    def require_organization(self) -> uuid.UUID:
        if self.organization_id is None:
            raise TenantContextError("this operation requires an organization context")
        return self.organization_id


def get_tenant(session: AsyncSession | Session) -> TenantContext | None:
    info = session.info
    ctx = info.get(_SESSION_KEY)
    return ctx if isinstance(ctx, TenantContext) else None


async def bind_tenant(session: AsyncSession, ctx: TenantContext | None) -> None:
    """Attach ``ctx`` to the session; applies immediately if a transaction is already open."""
    session.info[_SESSION_KEY] = ctx
    organization_id_var.set(str(ctx.organization_id) if ctx and ctx.organization_id else None)
    user_id_var.set(str(ctx.user_id) if ctx and ctx.user_id else None)
    if session.in_transaction():
        await session.execute(_SET_CONTEXT_SQL, _params(ctx))


@asynccontextmanager
async def tenant_session(
    factory: async_sessionmaker[AsyncSession], ctx: TenantContext | None
) -> AsyncIterator[AsyncSession]:
    """Open a session bound to ``ctx`` (used by API dependencies and background workers)."""
    async with factory() as session:
        await bind_tenant(session, ctx)
        yield session


def _params(ctx: TenantContext | None) -> dict[str, str]:
    return {
        "org": str(ctx.organization_id) if ctx and ctx.organization_id else "",
        "platform": "on" if ctx and ctx.is_platform_admin else "off",
    }


@event.listens_for(Session, "after_begin")
def _apply_tenant_on_begin(
    session: Session, transaction: SessionTransaction, connection: Connection
) -> None:
    # Always set both values — even with no context — so nothing is inherited.
    connection.execute(_SET_CONTEXT_SQL, _params(get_tenant(session)))
