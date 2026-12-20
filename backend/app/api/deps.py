"""FastAPI dependencies: database session, authenticated principal, permission checks.

Every authenticated request:
1. verifies the access token (signature, issuer, audience, expiry, type);
2. binds the tenant context from the token, so all further queries run under RLS;
3. confirms the session is still live (logout / reuse detection / deactivation take effect
   immediately, not after the token expires), the user is active and the organization is
   not suspended;
4. loads roles and permissions from the database (never trusted from the token).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from typing import Protocol

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.context import request_id_var
from app.core.errors import AuthenticationError, PermissionDeniedError
from app.core.permissions import P, SystemRole
from app.core.principal import DataScope, Principal, scope_for_roles
from app.core.rate_limit import API_PER_ORGANIZATION, API_PER_USER, RateLimiter
from app.core.security import InvalidTokenError, decode_access_token
from app.core.tenancy import TenantContext, bind_tenant
from app.integrations.email.sender import EmailSender
from app.integrations.storage.base import ObjectStorage
from app.models import Organization, User, UserSession
from app.models.enums import UserStatus
from app.repositories.auth import RoleRepository
from app.repositories.team import MembershipRepository
from app.services.audit import RequestMeta
from app.services.auth import BLOCKED_ORG_STATUSES, AuthService, OrganizationSuspendedError
from app.workers.dispatch import TaskDispatcher

_bearer = HTTPBearer(auto_error=False, description="Access token from /auth/login")
_WWW_AUTH = {"WWW-Authenticate": "Bearer"}


def get_settings_dep(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    """One session per request. Uncommitted work is rolled back when the request ends."""
    async with request.app.state.db_session_factory() as session:
        yield session


def get_request_meta(request: Request) -> RequestMeta:
    ua = request.headers.get("user-agent")
    return RequestMeta(
        ip=request.client.host if request.client else None,
        user_agent=ua[:500] if ua else None,
        request_id=request_id_var.get(),
    )


def get_rate_limiter(request: Request) -> RateLimiter:
    limiter: RateLimiter = request.app.state.rate_limiter
    return limiter


def get_email_sender(request: Request) -> EmailSender:
    sender: EmailSender = request.app.state.email_sender
    return sender


def get_storage(request: Request) -> ObjectStorage:
    storage: ObjectStorage = request.app.state.storage
    return storage


def get_dispatcher(request: Request) -> TaskDispatcher:
    dispatcher: TaskDispatcher = request.app.state.dispatcher
    return dispatcher


def get_auth_service(
    session: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
    meta: RequestMeta = Depends(get_request_meta),
    limiter: RateLimiter = Depends(get_rate_limiter),
) -> AuthService:
    return AuthService(session, settings, meta, limiter)


async def get_principal(
    request: Request,
    session: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> Principal:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AuthenticationError(headers=_WWW_AUTH)
    try:
        claims = decode_access_token(credentials.credentials, settings)
    except InvalidTokenError as exc:
        if exc.reason == "expired":
            raise AuthenticationError(
                "Your session has expired.", code="token_expired", headers=_WWW_AUTH
            ) from exc
        raise AuthenticationError(
            "Invalid access token.", code="invalid_token", headers=_WWW_AUTH
        ) from exc

    limiter: RateLimiter = request.app.state.rate_limiter
    await limiter.hit(API_PER_USER, str(claims.user_id))
    if claims.organization_id is not None:
        await limiter.hit(API_PER_ORGANIZATION, str(claims.organization_id))

    if claims.is_platform_admin:
        ctx = TenantContext.for_platform_admin(claims.user_id)
    elif claims.organization_id is not None:
        ctx = TenantContext.for_tenant(claims.organization_id, claims.user_id)
    else:
        raise AuthenticationError("Invalid access token.", code="invalid_token", headers=_WWW_AUTH)
    await bind_tenant(session, ctx)

    row = (
        await session.execute(
            select(
                User,
                UserSession,
                Organization.status,
                Organization.deleted_at,
                Organization.settings,
            )
            .join(UserSession, UserSession.user_id == User.id)
            .outerjoin(Organization, Organization.id == User.organization_id)
            .where(User.id == claims.user_id, UserSession.id == claims.session_id)
        )
    ).first()
    now = datetime.now(UTC)
    revoked = AuthenticationError(
        "Your session has ended. Please sign in again.", code="session_revoked", headers=_WWW_AUTH
    )
    if row is None:
        raise revoked
    user, user_session, org_status, org_deleted_at, org_settings = row
    if (
        user_session.revoked_at is not None
        or user_session.expires_at <= now
        or user.deleted_at is not None
        or user.status != UserStatus.ACTIVE.value
        or user.is_platform_admin != claims.is_platform_admin
        or user.organization_id != claims.organization_id
    ):
        raise revoked
    if not user.is_platform_admin and (
        org_deleted_at is not None or org_status in BLOCKED_ORG_STATUSES
    ):
        raise OrganizationSuspendedError()

    roles, permissions = await RoleRepository(session).roles_and_permissions(user.id)
    scope = scope_for_roles(roles, is_platform_admin=user.is_platform_admin)
    if (
        scope is DataScope.OWN
        and SystemRole.AGENT.value in roles
        and (org_settings or {}).get("agents_can_upload") is True
    ):
        # The organization lets agents upload their own calls (ORG-02 setting). The OWN data
        # scope limits them to calls recorded for themselves.
        permissions = permissions | {P.CALLS_UPLOAD.value}
    supervised: frozenset[uuid.UUID] = frozenset()
    members: frozenset[uuid.UUID] = frozenset()
    if scope is DataScope.TEAM:
        supervised, members = await MembershipRepository(session).supervised_scope(user.id)
    principal = Principal(
        user_id=user.id,
        organization_id=user.organization_id,
        session_id=user_session.id,
        email=user.email,
        full_name=user.full_name,
        is_platform_admin=user.is_platform_admin,
        roles=roles,
        permissions=permissions,
        supervised_team_ids=supervised,
        team_member_ids=members,
    )
    request.state.principal = principal
    return principal


async def get_optional_principal(
    request: Request,
    session: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> Principal | None:
    if credentials is None:
        return None
    try:
        return await get_principal(request, session, settings, credentials)
    except AuthenticationError:
        return None


def require(*permissions: P) -> Callable[..., Awaitable[Principal]]:
    """Dependency factory: the caller must hold **all** listed permissions."""

    async def _check(principal: Principal = Depends(get_principal)) -> Principal:
        if not principal.has(*permissions):
            raise PermissionDeniedError()
        return principal

    _check.__name__ = "require_" + "_".join(p.name.lower() for p in permissions)
    return _check


def require_csrf_header(request: Request) -> None:
    """Cookie-authenticated endpoints (refresh/logout) also require a custom header, which a
    cross-site form or image request cannot send (defense in depth on top of SameSite)."""
    if request.headers.get("x-callmind-csrf") != "1":
        raise PermissionDeniedError("Missing CSRF header.", code="csrf_failed")


class _ScopedService(Protocol):
    def __init__(self, session: AsyncSession, meta: RequestMeta, principal: Principal) -> None: ...


def scoped_service[S: _ScopedService](
    service: type[S], permission: P
) -> Callable[..., Awaitable[S]]:
    """Dependency building ``service`` for a principal holding ``permission``.

    The tenant context is already bound by :func:`get_principal` on the request's session.
    """

    async def _dep(
        session: AsyncSession = Depends(get_db),
        meta: RequestMeta = Depends(get_request_meta),
        principal: Principal = Depends(require(permission)),
    ) -> S:
        return service(session, meta, principal)

    return _dep
