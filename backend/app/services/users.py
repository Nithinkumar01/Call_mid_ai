"""Employee (user) management within one organization (EMP-01..07)."""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import ColumnElement, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, UnprocessableError
from app.core.permissions import SystemRole
from app.core.principal import Principal
from app.core.tenancy import bind_tenant
from app.integrations.email.sender import EmailMessage
from app.models import Plan, Role, TeamMembership, User, UserRole
from app.models.enums import UserStatus
from app.repositories.auth import RoleRepository, SessionRepository
from app.repositories.base import Paginated
from app.repositories.organization import (
    BranchRepository,
    CurrentOrganizationRepository,
    SubscriptionRepository,
)
from app.repositories.team import AGENT, SUPERVISOR, MembershipRepository, TeamRef, TeamRepository
from app.repositories.user import UserRepository
from app.schemas.common import PageParams
from app.schemas.user import UserCreateRequest, UserListParams, UserUpdateRequest
from app.services.audit import AuditService, RequestMeta
from app.services.auth import AuthService
from app.services.email_templates import invitation_email


class SeatLimitError(ConflictError):
    code = "seat_limit_reached"
    message = "Your plan's seat limit has been reached. Upgrade the plan or deactivate a user."


@dataclass(frozen=True, slots=True)
class UserWithRoles:
    user: User
    roles: list[str]
    team: TeamRef | None = None


class UserService:
    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        meta: RequestMeta,
        principal: Principal,
        auth: AuthService,
    ) -> None:
        if principal.organization_id is None:
            raise PermissionDeniedError(
                "Employee management is only available inside an organization."
            )
        self.session = session
        self.settings = settings
        self.principal = principal
        self.org_id: uuid.UUID = principal.organization_id
        self.users = UserRepository(session)
        self.roles = RoleRepository(session)
        self.memberships = MembershipRepository(session)
        self.audit = AuditService(session, meta)
        self.auth = auth

    # --- Queries --------------------------------------------------------------------------------

    def _scope_filter(self) -> list[ColumnElement[bool]]:
        visible = self.principal.visible_user_ids()
        return [] if visible is None else [User.id.in_(visible)]

    async def list_users(
        self, page: PageParams, params: UserListParams
    ) -> tuple[Paginated[User], dict[uuid.UUID, list[str]], dict[uuid.UUID, TeamRef]]:
        filters = self._scope_filter()
        if params.team_id:
            filters.append(
                User.id.in_(
                    select(TeamMembership.user_id).where(
                        TeamMembership.team_id == params.team_id, TeamMembership.role == AGENT
                    )
                )
            )
        if params.status:
            filters.append(User.status == params.status)
        if params.branch_id:
            filters.append(User.branch_id == params.branch_id)
        if params.role:
            filters.append(
                User.id.in_(
                    select(UserRole.user_id)
                    .join(Role, Role.id == UserRole.role_id)
                    .where(Role.code == params.role)
                )
            )
        result = await self.users.search(page, params.q, *filters)
        ids = [u.id for u in result.items]
        roles = await self.roles.role_codes_for_users(ids)
        teams = await self.memberships.primary_teams(ids)
        return result, roles, teams

    async def get(self, user_id: uuid.UUID) -> UserWithRoles:
        user = await self._get_visible(user_id)
        roles = await self.roles.role_codes_for_users([user.id])
        teams = await self.memberships.primary_teams([user.id])
        return UserWithRoles(user, roles[user.id], teams.get(user.id))

    async def _get_visible(self, user_id: uuid.UUID, *, for_update: bool = False) -> User:
        user = await self.users.get(user_id)
        visible = self.principal.visible_user_ids()
        if user is None or (visible is not None and user.id not in visible):
            # 404 (not 403): don't reveal that a record exists outside the caller's scope.
            raise NotFoundError("User not found.")
        if for_update:
            await self.session.refresh(user, with_for_update=True)
        return user

    # --- Commands -------------------------------------------------------------------------------

    async def invite(self, req: UserCreateRequest, outbox: list[EmailMessage]) -> UserWithRoles:
        await self._ensure_seat_available()
        if req.branch_id is not None:
            await self._ensure_branch(req.branch_id)
        if req.team_id is not None:
            if req.role != SystemRole.AGENT.value:
                raise _only_agents_have_a_team()
            await self._ensure_active_team(req.team_id)
        user = User(
            email=req.email,
            full_name=req.full_name,
            phone=req.phone,
            employee_code=req.employee_code,
            branch_id=req.branch_id,
            languages=req.languages,
            hire_date=req.hire_date,
            status=UserStatus.INVITED.value,
        )
        await self._save_new(user)
        await self.roles.set_user_roles(user, {req.role}, self.principal.user_id)
        if req.team_id is not None:
            await self.memberships.set_agent_team(
                self.org_id, user.id, req.team_id, self.principal.user_id
            )
        token = await self.auth.create_password_token(user, purpose="invite", now=datetime.now(UTC))
        self.audit.record(
            "user.invited",
            organization_id=self.org_id,
            actor_user_id=self.principal.user_id,
            resource_type="user",
            resource_id=user.id,
            details={"role": req.role, "team_id": str(req.team_id) if req.team_id else None},
        )
        outbox.append(await self._invitation(user, token))
        await self.session.commit()
        return await self.get(user.id)

    async def resend_invite(self, user_id: uuid.UUID, outbox: list[EmailMessage]) -> None:
        user = await self._get_visible(user_id, for_update=True)
        if user.status != UserStatus.INVITED.value:
            raise ConflictError(
                "Only invited users can be sent a new invitation.", code="not_invited"
            )
        token = await self.auth.create_password_token(user, purpose="invite", now=datetime.now(UTC))
        self.audit.record(
            "user.invite_resent",
            organization_id=self.org_id,
            actor_user_id=self.principal.user_id,
            resource_type="user",
            resource_id=user.id,
        )
        outbox.append(await self._invitation(user, token))
        await self.session.commit()

    async def update(self, user_id: uuid.UUID, req: UserUpdateRequest) -> UserWithRoles:
        user = await self._get_visible(user_id, for_update=True)
        changes = req.model_dump(exclude_unset=True)
        if "branch_id" in changes and changes["branch_id"] is not None:
            await self._ensure_branch(changes["branch_id"])
        if "full_name" in changes and changes["full_name"] is None:
            raise UnprocessableError("full_name cannot be empty.")
        if "languages" in changes and changes["languages"] is None:
            changes["languages"] = []
        team_change = "team_id" in changes
        team_id = changes.pop("team_id", None)
        if team_change:
            roles = (await self.roles.role_codes_for_users([user.id]))[user.id]
            if team_id is not None:
                if SystemRole.AGENT.value not in roles:
                    raise _only_agents_have_a_team()
                await self._ensure_active_team(team_id)
            await self.memberships.set_agent_team(
                self.org_id, user.id, team_id, self.principal.user_id
            )
        for field, value in changes.items():
            setattr(user, field, value)
        try:
            await self.session.flush()
        except IntegrityError as exc:
            await self.session.rollback()
            raise self._conflict(exc) from exc
        self.audit.record(
            "user.updated",
            organization_id=self.org_id,
            actor_user_id=self.principal.user_id,
            resource_type="user",
            resource_id=user.id,
            details={"fields": sorted([*changes, *(["team_id"] if team_change else [])])},
        )
        await self.session.commit()
        return await self.get(user.id)

    async def deactivate(self, user_id: uuid.UUID) -> UserWithRoles:
        if user_id == self.principal.user_id:
            raise ConflictError(
                "You cannot deactivate your own account.", code="cannot_deactivate_self"
            )
        await self._lock_admin_changes()
        user = await self._get_visible(user_id, for_update=True)
        if user.status == UserStatus.DISABLED.value:
            return await self.get(user.id)
        await self._ensure_not_last_admin(user, removing_admin=True)
        now = datetime.now(UTC)
        user.status = UserStatus.DISABLED.value
        revoked = await SessionRepository(self.session).revoke_all_for_user(
            user.id, now, "user_deactivated"
        )
        self.audit.record(
            "user.deactivated",
            organization_id=self.org_id,
            actor_user_id=self.principal.user_id,
            resource_type="user",
            resource_id=user.id,
            details={"sessions_revoked": revoked},
        )
        await self.session.commit()
        return await self.get(user.id)

    async def reactivate(self, user_id: uuid.UUID) -> UserWithRoles:
        user = await self._get_visible(user_id, for_update=True)
        if user.status != UserStatus.DISABLED.value:
            return await self.get(user.id)
        await self._ensure_seat_available()
        user.status = UserStatus.ACTIVE.value if user.password_hash else UserStatus.INVITED.value
        self.audit.record(
            "user.reactivated",
            organization_id=self.org_id,
            actor_user_id=self.principal.user_id,
            resource_type="user",
            resource_id=user.id,
        )
        await self.session.commit()
        return await self.get(user.id)

    async def set_roles(self, user_id: uuid.UUID, roles: set[str]) -> UserWithRoles:
        if user_id == self.principal.user_id:
            raise ConflictError("You cannot change your own roles.", code="cannot_change_own_roles")
        await self._lock_admin_changes()
        user = await self._get_visible(user_id, for_update=True)
        before = (await self.roles.role_codes_for_users([user.id]))[user.id]
        if SystemRole.ORG_ADMIN.value in before and SystemRole.ORG_ADMIN.value not in roles:
            await self._ensure_not_last_admin(user, removing_admin=True)
        await self.roles.set_user_roles(user, roles, self.principal.user_id)
        # Team assignments must match the roles: only agents have a primary team, and only
        # supervisors or admins supervise teams.
        removed: dict[str, list[str]] = {}
        if SystemRole.AGENT.value not in roles:
            removed[AGENT] = [str(t) for t in await self.memberships.remove_role(user.id, AGENT)]
        if not roles & {SystemRole.SUPERVISOR.value, SystemRole.ORG_ADMIN.value}:
            removed[SUPERVISOR] = [
                str(t) for t in await self.memberships.remove_role(user.id, SUPERVISOR)
            ]
        self.audit.record(
            "user.roles_changed",
            organization_id=self.org_id,
            actor_user_id=self.principal.user_id,
            resource_type="user",
            resource_id=user.id,
            details={
                "before": sorted(before),
                "after": sorted(roles),
                "team_memberships_removed": {k: v for k, v in removed.items() if v},
            },
        )
        await self.session.commit()
        return await self.get(user.id)

    # --- Helpers --------------------------------------------------------------------------------

    async def _save_new(self, user: User) -> None:
        try:
            await self.users.add(user)
        except IntegrityError as exc:
            await self.session.rollback()
            raise self._conflict(exc) from exc

    @staticmethod
    def _conflict(exc: IntegrityError) -> ConflictError:
        text = str(exc.orig)
        if "uq_users_email_active" in text:
            return ConflictError("A user with this email already exists.", code="email_taken")
        if "uq_users_org_employee_code" in text:
            return ConflictError(
                "This employee code is already in use.", code="employee_code_taken"
            )
        return ConflictError()

    async def _ensure_branch(self, branch_id: uuid.UUID) -> None:
        if await BranchRepository(self.session).get(branch_id) is None:
            raise UnprocessableError("The selected branch does not exist.", code="invalid_branch")

    async def _ensure_active_team(self, team_id: uuid.UUID) -> None:
        if await TeamRepository(self.session).get_active(team_id) is None:
            raise UnprocessableError("The selected team does not exist.", code="invalid_team")

    async def _ensure_seat_available(self) -> None:
        subscription = await SubscriptionRepository(self.session).get_live()
        if subscription is None:
            raise ConflictError(
                "The organization has no active subscription.", code="no_subscription"
            )
        plan = await self.session.get(Plan, subscription.plan_id)
        seats = plan.limits.get("seats") if plan else 0
        if seats is None:
            return  # unlimited
        used = await self.session.scalar(
            select(func.count())
            .select_from(User)
            .where(
                User.organization_id == self.org_id,
                User.deleted_at.is_(None),
                User.status != UserStatus.DISABLED.value,
            )
        )
        if int(used or 0) >= int(seats):
            raise SeatLimitError()

    async def _ensure_not_last_admin(self, user: User, *, removing_admin: bool) -> None:
        roles = (await self.roles.role_codes_for_users([user.id]))[user.id]
        if not removing_admin or SystemRole.ORG_ADMIN.value not in roles:
            return
        if user.status != UserStatus.ACTIVE.value:
            return
        admins = await self.roles.count_active_with_role(self.org_id, SystemRole.ORG_ADMIN.value)
        if admins <= 1:
            raise ConflictError(
                "The organization must keep at least one active admin.", code="last_admin"
            )

    async def _lock_admin_changes(self) -> None:
        """Serialize operations that can remove an org admin, per organization.

        Without this, two admins demoting each other concurrently would both see "2 admins"
        and leave none. It must be the first lock the transaction takes (before any row lock),
        otherwise two requests acquire locks in opposite orders and deadlock. The lock is
        transaction-scoped and released on commit/rollback.
        """
        await self.session.execute(
            text("SELECT pg_advisory_xact_lock(:key)"),
            {"key": _advisory_key("org-admins", self.org_id)},
        )

    async def _invitation(self, user: User, token: str) -> EmailMessage:
        org = await CurrentOrganizationRepository(self.session).get()
        return invitation_email(
            to=user.email,
            name=user.full_name,
            organization=org.name if org else "your organization",
            inviter=self.principal.full_name,
            base_url=self.settings.app_base_url,
            token=token,
            ttl_hours=self.settings.invite_ttl_hours,
        )


def _only_agents_have_a_team() -> UnprocessableError:
    return UnprocessableError(
        "Only agents have a primary team. Assign supervisors from the team page.",
        code="team_requires_agent",
    )


def _advisory_key(namespace: str, org_id: uuid.UUID) -> int:
    """Stable signed 64-bit key for pg_advisory_xact_lock."""
    digest = hashlib.sha256(f"{namespace}:{org_id}".encode()).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


async def bound_user_service(
    session: AsyncSession,
    settings: Settings,
    meta: RequestMeta,
    principal: Principal,
    auth: AuthService,
) -> UserService:
    await bind_tenant(session, principal.tenant)
    return UserService(session, settings, meta, principal, auth)
