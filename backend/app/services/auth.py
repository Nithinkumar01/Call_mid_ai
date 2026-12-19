"""Authentication: registration, login, refresh-token rotation, logout, password reset.

Security properties (MASTER_REQUIREMENTS AUTH-01..09):
* Generic failures ("Invalid email or password.") with equal-cost hashing for unknown users,
  so responses do not reveal whether an account exists.
* Lockout after ``login_max_failures`` consecutive failures, for ``login_lockout_minutes``.
* Refresh tokens are opaque, stored hashed, rotated on every use. Presenting a token that was
  already rotated is treated as theft: the whole session family is revoked.
* Password reset/invite tokens are single-use, short-lived and stored hashed. A reset revokes
  every session of the user.
* Emails are queued in ``outbox`` and sent by the caller only after the transaction commits.
"""

from __future__ import annotations

import logging
import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import (
    AppError,
    AuthenticationError,
    BadRequestError,
    ConflictError,
    ServiceUnavailableError,
)
from app.core.permissions import SystemRole
from app.core.principal import Principal
from app.core.rate_limit import (
    LOGIN_PER_ACCOUNT,
    LOGIN_PER_IP,
    PASSWORD_RESET_PER_ACCOUNT,
    PASSWORD_RESET_PER_IP,
    REFRESH_PER_IP,
    REGISTER_PER_IP,
    RateLimiter,
)
from app.core.security import (
    create_access_token,
    generate_token,
    hash_password,
    hash_token,
    password_policy_errors,
    verify_password,
)
from app.core.tenancy import TenantContext, bind_tenant
from app.integrations.email.sender import EmailMessage
from app.models import Organization, PasswordResetToken, Subscription, User, UserSession
from app.models.enums import OrganizationStatus, SubscriptionStatus, UserStatus
from app.models.organization import (
    DEFAULT_RETENTION_DAYS_AUDIO,
    DEFAULT_RETENTION_DAYS_TRANSCRIPT,
)
from app.repositories.auth import (
    PasswordTokenRepository,
    PreAuthLookups,
    RoleRepository,
    SessionRepository,
)
from app.repositories.organization import PlanRepository
from app.schemas.auth import LoginRequest, RegisterOrganizationRequest
from app.services.audit import AuditService, RequestMeta
from app.services.email_templates import password_reset_email
from app.utils.ids import uuid7

logger = logging.getLogger(__name__)

INVALID_CREDENTIALS = "Invalid email or password. Repeated failures pause sign-in briefly."
BLOCKED_ORG_STATUSES = frozenset(
    {OrganizationStatus.SUSPENDED.value, OrganizationStatus.CANCELLED.value}
)


class OrganizationSuspendedError(AppError):
    status_code, code = 403, "organization_suspended"
    message = "This organization's access is suspended. Contact your administrator."


@dataclass(frozen=True, slots=True)
class IssuedTokens:
    access_token: str
    access_expires_at: datetime
    refresh_token: str
    refresh_expires_at: datetime
    user_id: uuid.UUID
    session_id: uuid.UUID


def _slugify(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:50].strip("-") or "org"
    return f"{base}-{secrets.token_hex(3)}"


def _now() -> datetime:
    return datetime.now(UTC)


class AuthService:
    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        meta: RequestMeta,
        limiter: RateLimiter,
    ) -> None:
        self.session = session
        self.settings = settings
        self.meta = meta
        self.limiter = limiter
        self.audit = AuditService(session, meta)
        self.lookups = PreAuthLookups(session)

    # --- Registration ---------------------------------------------------------------------------

    async def register_organization(self, req: RegisterOrganizationRequest) -> IssuedTokens:
        await self.limiter.hit(REGISTER_PER_IP, self.meta.ip or "unknown")
        now = _now()
        org_id = uuid7()
        # The new organization's id is the tenant context, so RLS WITH CHECK admits the inserts.
        await bind_tenant(self.session, TenantContext.for_tenant(org_id))

        plan = await PlanRepository(self.session).get_active_by_code("trial")
        if plan is None:
            logger.error("trial_plan_missing")
            raise ServiceUnavailableError("Registration is temporarily unavailable.")

        password_hash = await hash_password(req.password, self.settings)
        org = Organization(
            id=org_id,
            name=req.organization_name,
            slug=_slugify(req.organization_name),
            industry=req.industry.value,
            country=req.country,
            timezone=req.timezone,
            status=OrganizationStatus.TRIAL.value,
        )
        # Retention defaults may exceed what the plan allows; never start above the plan limit.
        max_days = plan.limits.get("max_retention_days")
        if isinstance(max_days, int):
            org.retention_days_audio = min(DEFAULT_RETENTION_DAYS_AUDIO, max_days)
            org.retention_days_transcript = min(DEFAULT_RETENTION_DAYS_TRANSCRIPT, max_days)
        trial_end = now + timedelta(days=plan.trial_days)
        user = User(
            organization_id=org_id,
            email=req.email,
            full_name=req.full_name,
            password_hash=password_hash,
            status=UserStatus.ACTIVE.value,
            password_changed_at=now,
            last_login_at=now,
        )
        self.session.add(org)
        await self.session.flush()
        self.session.add_all(
            [
                Subscription(
                    organization_id=org_id,
                    plan_id=plan.id,
                    status=SubscriptionStatus.TRIALING.value,
                    trial_ends_at=trial_end,
                    current_period_start=now,
                    current_period_end=trial_end,
                ),
                user,
            ]
        )
        try:
            await self.session.flush()
        except IntegrityError as exc:
            await self.session.rollback()
            if "uq_users_email_active" in str(exc.orig):
                raise ConflictError(
                    "An account with this email already exists.", code="email_taken"
                ) from exc
            raise

        await RoleRepository(self.session).set_user_roles(user, {SystemRole.ORG_ADMIN.value}, None)
        self.audit.record(
            "organization.registered",
            organization_id=org_id,
            actor_user_id=user.id,
            resource_type="organization",
            resource_id=org_id,
            details={"plan": plan.code, "industry": org.industry},
        )
        tokens = await self._issue_session(user, family_id=None)
        await self.session.commit()
        return tokens

    # --- Login ----------------------------------------------------------------------------------

    async def login(self, req: LoginRequest) -> IssuedTokens:
        await self.limiter.hit(LOGIN_PER_IP, self.meta.ip or "unknown")
        await self.limiter.hit(LOGIN_PER_ACCOUNT, req.email)
        now = _now()

        route = await self.lookups.user_by_email(req.email)
        if route is None:
            await verify_password(req.password, None, self.settings)  # equalize timing
            await self.lookups.audit_anonymous(
                "auth.login_failed",
                ip=self.meta.ip,
                user_agent=self.meta.user_agent,
                request_id=self.meta.request_id,
                metadata={"reason": "unknown_account"},
            )
            await self.session.commit()
            raise AuthenticationError(INVALID_CREDENTIALS, code="invalid_credentials")

        await bind_tenant(
            self.session, self._context_for(route.organization_id, route.is_platform_admin)
        )
        user = await self.session.get(User, route.user_id, with_for_update=True)
        if user is None or user.deleted_at is not None:
            raise AuthenticationError(INVALID_CREDENTIALS, code="invalid_credentials")

        if user.locked_until is not None and user.locked_until > now:
            await verify_password(req.password, None, self.settings)
            self._audit_login_failure(user, "locked")
            await self.session.commit()
            raise AuthenticationError(INVALID_CREDENTIALS, code="invalid_credentials")

        check = await verify_password(req.password, user.password_hash, self.settings)
        if not check.valid or user.status != UserStatus.ACTIVE.value:
            reason = "bad_password" if not check.valid else f"status_{user.status}"
            if not check.valid:
                user.failed_login_count += 1
                if user.failed_login_count >= self.settings.login_max_failures:
                    user.locked_until = now + timedelta(minutes=self.settings.login_lockout_minutes)
                    user.failed_login_count = 0
                    reason = "locked_now"
            self._audit_login_failure(user, reason)
            await self.session.commit()
            raise AuthenticationError(INVALID_CREDENTIALS, code="invalid_credentials")

        await self._ensure_organization_allowed(user)

        if check.needs_rehash:
            user.password_hash = await hash_password(req.password, self.settings)
        user.failed_login_count = 0
        user.locked_until = None
        user.last_login_at = now
        self.audit.record(
            "auth.login_succeeded",
            organization_id=user.organization_id,
            actor_user_id=user.id,
            resource_type="user",
            resource_id=user.id,
        )
        tokens = await self._issue_session(user, family_id=None)
        await self.session.commit()
        return tokens

    def _audit_login_failure(self, user: User, reason: str) -> None:
        self.audit.record(
            "auth.login_failed",
            organization_id=user.organization_id,
            actor_user_id=user.id,
            resource_type="user",
            resource_id=user.id,
            details={"reason": reason},
        )

    # --- Refresh / logout -----------------------------------------------------------------------

    async def refresh(self, refresh_token: str | None) -> IssuedTokens:
        await self.limiter.hit(REFRESH_PER_IP, self.meta.ip or "unknown")
        if not refresh_token:
            raise AuthenticationError(
                "Your session has ended. Please sign in again.", code="session_missing"
            )
        route = await self.lookups.session_by_token_hash(hash_token(refresh_token))
        if route is None:
            raise AuthenticationError(
                "Your session has ended. Please sign in again.", code="session_invalid"
            )

        await bind_tenant(
            self.session, self._context_for(route.organization_id, route.organization_id is None)
        )
        sessions = SessionRepository(self.session)
        current = await sessions.get_for_update(route.id)
        now = _now()
        if current is None:
            raise AuthenticationError(
                "Your session has ended. Please sign in again.", code="session_invalid"
            )

        if current.revoked_at is not None:
            if current.revoked_reason == "rotated":
                # A rotated token was presented again: someone holds a copy. Kill the family.
                revoked = await sessions.revoke_family(current.family_id, now, "reuse_detected")
                self.audit.record(
                    "auth.refresh_token_reuse",
                    organization_id=current.organization_id,
                    actor_user_id=current.user_id,
                    resource_type="session_family",
                    resource_id=current.family_id,
                    details={"sessions_revoked": revoked},
                )
                await self.session.commit()
                logger.warning(
                    "refresh_token_reuse_detected", extra={"family": str(current.family_id)}
                )
            raise AuthenticationError(
                "Your session has ended. Please sign in again.", code="session_revoked"
            )

        if current.expires_at <= now:
            raise AuthenticationError(
                "Your session has expired. Please sign in again.", code="session_expired"
            )

        user = await self.session.get(User, current.user_id)
        if user is None or user.deleted_at is not None or user.status != UserStatus.ACTIVE.value:
            await sessions.revoke_family(current.family_id, now, "user_inactive")
            await self.session.commit()
            raise AuthenticationError(
                "Your session has ended. Please sign in again.", code="session_revoked"
            )
        await self._ensure_organization_allowed(user)

        tokens = await self._issue_session(user, family_id=current.family_id)
        current.revoked_at = now
        current.revoked_reason = "rotated"
        current.replaced_by_id = tokens.session_id
        current.last_used_at = now
        await self.session.commit()
        return tokens

    async def logout(self, refresh_token: str | None, principal: Principal | None) -> None:
        """Idempotent: always succeeds, revoking whichever session can be identified."""
        now = _now()
        target: uuid.UUID | None = None
        if refresh_token:
            route = await self.lookups.session_by_token_hash(hash_token(refresh_token))
            if route is not None:
                await bind_tenant(
                    self.session,
                    self._context_for(route.organization_id, route.organization_id is None),
                )
                target = route.id
        if target is None and principal is not None:
            await bind_tenant(self.session, principal.tenant)
            target = principal.session_id
        if target is None:
            return
        row = await SessionRepository(self.session).get_for_update(target)
        if row is not None and row.revoked_at is None:
            row.revoked_at = now
            row.revoked_reason = "logout"
            self.audit.record(
                "auth.logout",
                organization_id=row.organization_id,
                actor_user_id=row.user_id,
                resource_type="session",
                resource_id=row.id,
            )
        await self.session.commit()

    async def logout_all(self, principal: Principal) -> int:
        await bind_tenant(self.session, principal.tenant)
        count = await SessionRepository(self.session).revoke_all_for_user(
            principal.user_id, _now(), "logout_all"
        )
        self.audit.record(
            "auth.logout_all",
            organization_id=principal.organization_id,
            actor_user_id=principal.user_id,
            resource_type="user",
            resource_id=principal.user_id,
            details={"sessions_revoked": count},
        )
        await self.session.commit()
        return count

    # --- Password reset / invitation acceptance -------------------------------------------------

    async def forgot_password(self, email: str, outbox: list[EmailMessage]) -> None:
        """Always succeeds from the caller's point of view (no account enumeration)."""
        await self.limiter.hit(PASSWORD_RESET_PER_IP, self.meta.ip or "unknown")
        await self.limiter.hit(PASSWORD_RESET_PER_ACCOUNT, email)
        route = await self.lookups.user_by_email(email)
        if route is None:
            return
        await bind_tenant(
            self.session, self._context_for(route.organization_id, route.is_platform_admin)
        )
        user = await self.session.get(User, route.user_id)
        if user is None or user.deleted_at is not None or user.status != UserStatus.ACTIVE.value:
            return
        now = _now()
        token = await self.create_password_token(user, purpose="reset", now=now)
        self.audit.record(
            "auth.password_reset_requested",
            organization_id=user.organization_id,
            actor_user_id=user.id,
            resource_type="user",
            resource_id=user.id,
        )
        await self.session.commit()
        outbox.append(
            password_reset_email(
                to=user.email,
                name=user.full_name,
                base_url=self.settings.app_base_url,
                token=token,
                ttl_minutes=self.settings.password_reset_ttl_minutes,
            )
        )

    async def create_password_token(self, user: User, *, purpose: str, now: datetime) -> str:
        """Create a single-use token (previous unused tokens of the user are invalidated)."""
        await PasswordTokenRepository(self.session).invalidate_unused(user.id, now)
        token = generate_token()
        ttl = (
            timedelta(hours=self.settings.invite_ttl_hours)
            if purpose == "invite"
            else timedelta(minutes=self.settings.password_reset_ttl_minutes)
        )
        self.session.add(
            PasswordResetToken(
                user_id=user.id,
                organization_id=user.organization_id,
                token_hash=hash_token(token),
                purpose=purpose,
                expires_at=now + ttl,
                requested_ip=self.meta.ip,
            )
        )
        await self.session.flush()
        return token

    async def reset_password(self, token: str, new_password: str) -> None:
        invalid = BadRequestError(
            "This link is invalid or has expired. Request a new one.", code="invalid_token"
        )
        await self.limiter.hit(PASSWORD_RESET_PER_IP, self.meta.ip or "unknown")
        route = await self.lookups.password_token_by_hash(hash_token(token))
        if route is None:
            raise invalid
        await bind_tenant(
            self.session, self._context_for(route.organization_id, route.organization_id is None)
        )
        record = await PasswordTokenRepository(self.session).get_for_update(route.id)
        now = _now()
        if record is None or record.used_at is not None or record.expires_at <= now:
            raise invalid
        user = await self.session.get(User, record.user_id, with_for_update=True)
        if user is None or user.deleted_at is not None or user.status == UserStatus.DISABLED.value:
            raise invalid
        if record.purpose == "invite" and user.status != UserStatus.INVITED.value:
            raise invalid
        errors = password_policy_errors(new_password, email=user.email)
        if errors:
            raise BadRequestError("Password " + "; ".join(errors) + ".", code="weak_password")
        await self._ensure_organization_allowed(user)

        user.password_hash = await hash_password(new_password, self.settings)
        user.password_changed_at = now
        user.failed_login_count = 0
        user.locked_until = None
        if record.purpose == "invite":
            user.status = UserStatus.ACTIVE.value
            user.email_verified_at = now
        record.used_at = now
        await PasswordTokenRepository(self.session).invalidate_unused(user.id, now)
        revoked = await SessionRepository(self.session).revoke_all_for_user(
            user.id, now, "password_reset"
        )
        self.audit.record(
            "auth.invitation_accepted" if record.purpose == "invite" else "auth.password_reset",
            organization_id=user.organization_id,
            actor_user_id=user.id,
            resource_type="user",
            resource_id=user.id,
            details={"sessions_revoked": revoked},
        )
        await self.session.commit()

    async def change_password(self, principal: Principal, current: str, new: str) -> None:
        await bind_tenant(self.session, principal.tenant)
        user = await self.session.get(User, principal.user_id, with_for_update=True)
        if user is None:
            raise AuthenticationError()
        check = await verify_password(current, user.password_hash, self.settings)
        if not check.valid:
            raise BadRequestError(
                "Your current password is incorrect.", code="invalid_current_password"
            )
        errors = password_policy_errors(new, email=user.email)
        if errors:
            raise BadRequestError("Password " + "; ".join(errors) + ".", code="weak_password")
        now = _now()
        user.password_hash = await hash_password(new, self.settings)
        user.password_changed_at = now
        revoked = await SessionRepository(self.session).revoke_all_for_user(
            user.id, now, "password_changed", except_id=principal.session_id
        )
        self.audit.record(
            "auth.password_changed",
            organization_id=user.organization_id,
            actor_user_id=user.id,
            resource_type="user",
            resource_id=user.id,
            details={"other_sessions_revoked": revoked},
        )
        await self.session.commit()

    # --- Helpers --------------------------------------------------------------------------------

    @staticmethod
    def _context_for(organization_id: uuid.UUID | None, is_platform_admin: bool) -> TenantContext:
        if organization_id is None:
            if not is_platform_admin:
                raise AuthenticationError(INVALID_CREDENTIALS, code="invalid_credentials")
            return TenantContext.for_platform_admin()
        return TenantContext.for_tenant(organization_id)

    async def _ensure_organization_allowed(self, user: User) -> None:
        if user.is_platform_admin:
            return
        org = await self.session.get(Organization, user.organization_id)
        if org is None or org.deleted_at is not None or org.status in BLOCKED_ORG_STATUSES:
            raise OrganizationSuspendedError()

    async def _issue_session(self, user: User, family_id: uuid.UUID | None) -> IssuedTokens:
        now = _now()
        refresh = generate_token()
        refresh_expires = now + timedelta(days=self.settings.refresh_token_ttl_days)
        row = UserSession(
            id=uuid7(),
            user_id=user.id,
            organization_id=user.organization_id,
            family_id=family_id or uuid7(),
            refresh_token_hash=hash_token(refresh),
            expires_at=refresh_expires,
            last_used_at=now,
            ip_address=self.meta.ip,
            user_agent=self.meta.user_agent,
        )
        self.session.add(row)
        await self.session.flush()
        access, access_expires = create_access_token(
            self.settings,
            user_id=user.id,
            organization_id=user.organization_id,
            session_id=row.id,
            is_platform_admin=user.is_platform_admin,
            now=now,
        )
        return IssuedTokens(
            access_token=access,
            access_expires_at=access_expires,
            refresh_token=refresh,
            refresh_expires_at=refresh_expires,
            user_id=user.id,
            session_id=row.id,
        )
