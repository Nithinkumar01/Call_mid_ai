"""Organization profile and settings (ORG-01, ORG-02) and branches (ORG-03)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, UnprocessableError
from app.core.principal import Principal
from app.models import Branch, Organization, Plan, Team, User
from app.repositories.base import Paginated, escape_like
from app.repositories.organization import (
    BranchRepository,
    CurrentOrganizationRepository,
    SubscriptionRepository,
)
from app.schemas.common import PageParams
from app.schemas.organization import (
    BranchCreateRequest,
    BranchListParams,
    BranchUpdateRequest,
    OrganizationResponse,
    OrganizationSettings,
    OrganizationUpdateRequest,
)
from app.services.audit import AuditService, RequestMeta


def _require_org(principal: Principal) -> uuid.UUID:
    if principal.organization_id is None:
        raise PermissionDeniedError("This is only available inside an organization.")
    return principal.organization_id


def _merge(base: dict[str, Any], changes: dict[str, Any]) -> dict[str, Any]:
    """Deep-merge ``changes`` into ``base`` (nested dicts merge, other values replace)."""
    merged = dict(base)
    for key, value in changes.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge(merged[key], value)
        else:
            merged[key] = value
    return merged


class OrganizationService:
    def __init__(self, session: AsyncSession, meta: RequestMeta, principal: Principal) -> None:
        self.session = session
        self.principal = principal
        self.org_id = _require_org(principal)
        self.audit = AuditService(session, meta)

    async def _max_retention_days(self) -> int | None:
        subscription = await SubscriptionRepository(self.session).get_live()
        if subscription is None:
            return None
        plan = await self.session.get(Plan, subscription.plan_id)
        value = plan.limits.get("max_retention_days") if plan else None
        return value if isinstance(value, int) else None

    async def _load(self, *, for_update: bool = False) -> Organization:
        org = await CurrentOrganizationRepository(self.session).get()
        if org is None:
            raise NotFoundError("Organization not found.")
        if for_update:
            await self.session.refresh(org, with_for_update=True)
        return org

    def _response(self, org: Organization, max_days: int | None) -> OrganizationResponse:
        return OrganizationResponse(
            id=org.id,
            name=org.name,
            slug=org.slug,
            status=org.status,
            industry=org.industry,
            country=org.country,
            timezone=org.timezone,
            default_language=org.default_language,
            retention_days_audio=org.retention_days_audio,
            retention_days_transcript=org.retention_days_transcript,
            max_retention_days=max_days,
            settings=OrganizationSettings.model_validate(org.settings or {}),
            has_logo=org.logo_storage_key is not None,
            logo_updated_at=org.logo_updated_at,
            created_at=org.created_at,
        )

    async def get(self) -> OrganizationResponse:
        return self._response(await self._load(), await self._max_retention_days())

    async def update(self, req: OrganizationUpdateRequest) -> OrganizationResponse:
        org = await self._load(for_update=True)  # serializes concurrent settings merges
        changes = req.model_dump(exclude_unset=True, exclude={"settings"})
        for key in ("name", "industry", "country", "timezone", "default_language"):
            if key in changes and changes[key] is None:
                raise UnprocessableError(f"{key} cannot be empty.")

        current = OrganizationSettings.model_validate(org.settings or {})
        settings = current
        if req.settings is not None:
            patch = req.settings.model_dump(exclude_unset=True, exclude_none=True)
            settings = OrganizationSettings.model_validate(_merge(current.model_dump(), patch))

        default_language = changes.get("default_language", org.default_language)
        if default_language not in settings.allowed_languages:
            raise UnprocessableError(
                "The default language must be one of the allowed languages.",
                code="default_language_not_allowed",
            )

        max_days = await self._max_retention_days()
        for key in ("retention_days_audio", "retention_days_transcript"):
            if key not in changes:
                continue
            if changes[key] is None:
                raise UnprocessableError(f"{key} cannot be empty.")
            if max_days is not None and changes[key] > max_days:
                raise UnprocessableError(
                    f"Your plan keeps data for at most {max_days} days.",
                    code="retention_exceeds_plan",
                    details={"max_retention_days": max_days},
                )

        for key, value in changes.items():
            setattr(org, key, value.value if hasattr(value, "value") else value)
        changed_settings = settings != current
        if changed_settings:
            org.settings = settings.model_dump()
        fields = sorted([*changes, *(["settings"] if changed_settings else [])])
        if fields:
            self.audit.record(
                "organization.updated",
                organization_id=self.org_id,
                actor_user_id=self.principal.user_id,
                resource_type="organization",
                resource_id=self.org_id,
                details={"fields": fields},
            )
        await self.session.commit()
        return self._response(org, max_days)


class BranchService:
    def __init__(self, session: AsyncSession, meta: RequestMeta, principal: Principal) -> None:
        self.session = session
        self.principal = principal
        self.org_id = _require_org(principal)
        self.branches = BranchRepository(session)
        self.audit = AuditService(session, meta)

    async def counts(self, branch_ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[int, int]]:
        """branch id → (employees, active teams)."""
        if not branch_ids:
            return {}
        user_rows = await self.session.execute(
            select(User.branch_id, func.count())
            .where(User.branch_id.in_(branch_ids), User.deleted_at.is_(None))
            .group_by(User.branch_id)
        )
        team_rows = await self.session.execute(
            select(Team.branch_id, func.count())
            .where(Team.branch_id.in_(branch_ids), Team.archived_at.is_(None))
            .group_by(Team.branch_id)
        )
        users: dict[uuid.UUID | None, int] = dict(user_rows.all())
        teams: dict[uuid.UUID | None, int] = dict(team_rows.all())
        return {b: (int(users.get(b, 0)), int(teams.get(b, 0))) for b in branch_ids}

    async def list(self, page: PageParams, params: BranchListParams) -> Paginated[Branch]:
        filters = []
        if params.q:
            pattern = f"%{escape_like(params.q)}%"
            filters.append(
                or_(
                    Branch.name.ilike(pattern, escape="\\"),
                    Branch.code.ilike(pattern, escape="\\"),
                    Branch.city.ilike(pattern, escape="\\"),
                )
            )
        return await self.branches.list(page, *filters, order_by=(Branch.name, Branch.id))

    async def get(self, branch_id: uuid.UUID) -> Branch:
        branch = await self.branches.get(branch_id)
        if branch is None:
            raise NotFoundError("Branch not found.")
        return branch

    async def create(self, req: BranchCreateRequest) -> Branch:
        branch = Branch(**req.model_dump())
        try:
            await self.branches.add(branch)
        except IntegrityError as exc:
            await self.session.rollback()
            raise _branch_conflict(exc) from exc
        self._audit("branch.created", branch.id, {"code": branch.code})
        await self.session.commit()
        return branch

    async def update(self, branch_id: uuid.UUID, req: BranchUpdateRequest) -> Branch:
        branch = await self.get(branch_id)
        changes = req.model_dump(exclude_unset=True)
        for key in ("name", "code"):
            if key in changes and changes[key] is None:
                raise UnprocessableError(f"{key} cannot be empty.")
        for key, value in changes.items():
            setattr(branch, key, value)
        try:
            await self.session.flush()
        except IntegrityError as exc:
            await self.session.rollback()
            raise _branch_conflict(exc) from exc
        self._audit("branch.updated", branch.id, {"fields": sorted(changes)})
        await self.session.commit()
        await self.session.refresh(branch)  # updated_at is set by the database
        return branch

    async def delete(self, branch_id: uuid.UUID) -> None:
        branch = await self.get(branch_id)
        employees, teams = (await self.counts([branch.id]))[branch.id]
        if employees or teams:
            raise ConflictError(
                "Move this branch's employees and teams to another branch first.",
                code="branch_in_use",
                details={"employees": employees, "teams": teams},
            )
        branch.deleted_at = datetime.now(UTC)
        self._audit("branch.deleted", branch.id, {"code": branch.code})
        await self.session.commit()

    def _audit(self, action: str, branch_id: uuid.UUID, details: dict[str, Any]) -> None:
        self.audit.record(
            action,
            organization_id=self.org_id,
            actor_user_id=self.principal.user_id,
            resource_type="branch",
            resource_id=branch_id,
            details=details,
        )


def _branch_conflict(exc: IntegrityError) -> ConflictError:
    if "uq_branches_org_code" in str(exc.orig):
        return ConflictError("A branch with this code already exists.", code="branch_code_taken")
    return ConflictError()
