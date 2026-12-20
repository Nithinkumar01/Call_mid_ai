"""QA scorecards (QA-01 to QA-04).

Every save creates a new **immutable** version; the template points at its current version.
Evaluations record the exact version they used, so editing a scorecard never changes past
scores. One active scorecard per organization may be the default: it scores every analysed call.
"""

from __future__ import annotations

import uuid

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError
from app.core.permissions import P
from app.core.principal import Principal
from app.models import Evaluation, QATemplate, QATemplateVersion
from app.models.enums import TemplateStatus
from app.schemas.qa import (
    Criterion,
    TemplateInput,
    TemplateResponse,
    TemplateVersionSummary,
)
from app.services.audit import AuditService, RequestMeta


async def default_template(
    session: AsyncSession, organization_id: uuid.UUID
) -> tuple[QATemplate, QATemplateVersion] | None:
    """The organization's default scorecard and its current version, if any."""
    row = (
        await session.execute(
            select(QATemplate, QATemplateVersion)
            .join(
                QATemplateVersion,
                (QATemplateVersion.template_id == QATemplate.id)
                & (QATemplateVersion.version == QATemplate.current_version),
            )
            .where(
                QATemplate.organization_id == organization_id,
                QATemplate.is_default.is_(True),
                QATemplate.status == TemplateStatus.ACTIVE.value,
            )
        )
    ).first()
    return (row[0], row[1]) if row else None


def criteria_of(version: QATemplateVersion) -> list[Criterion]:
    return [Criterion.model_validate(c) for c in version.criteria]


class TemplateService:
    def __init__(self, session: AsyncSession, meta: RequestMeta, principal: Principal) -> None:
        if principal.organization_id is None:
            raise PermissionDeniedError("This is only available inside an organization.")
        self.session = session
        self.principal = principal
        self.org_id: uuid.UUID = principal.organization_id
        self.audit = AuditService(session, meta)

    def _require(self, permission: P) -> None:
        if not self.principal.has(permission):
            raise PermissionDeniedError()

    def _audit(self, action: str, template_id: uuid.UUID, details: dict[str, object]) -> None:
        self.audit.record(
            action,
            organization_id=self.org_id,
            actor_user_id=self.principal.user_id,
            resource_type="qa_template",
            resource_id=template_id,
            details=details,
        )

    async def _get(self, template_id: uuid.UUID, *, for_update: bool = False) -> QATemplate:
        stmt = select(QATemplate).where(
            QATemplate.organization_id == self.org_id, QATemplate.id == template_id
        )
        template = await self.session.scalar(stmt.with_for_update() if for_update else stmt)
        if template is None:
            raise NotFoundError("Scorecard not found.")
        return template

    async def _response(self, template: QATemplate, *, with_versions: bool) -> TemplateResponse:
        versions = (
            await self.session.scalars(
                select(QATemplateVersion)
                .where(QATemplateVersion.template_id == template.id)
                .order_by(QATemplateVersion.version.desc())
            )
        ).all()
        current = next(v for v in versions if v.version == template.current_version)
        used = await self.session.scalar(
            select(func.count())
            .select_from(Evaluation)
            .where(Evaluation.template_id == template.id)
        )
        return TemplateResponse(
            id=template.id,
            name=template.name,
            description=template.description,
            status=template.status,
            is_default=template.is_default,
            current_version=template.current_version,
            version_id=current.id,
            criteria=criteria_of(current),
            critical_fail_mode=current.critical_fail_mode,
            cap_percent=current.cap_percent,
            max_score=current.max_score,
            created_at=template.created_at,
            updated_at=template.updated_at,
            versions=[
                TemplateVersionSummary(
                    id=v.id, version=v.version, created_at=v.created_at, max_score=v.max_score
                )
                for v in versions
            ]
            if with_versions
            else [],
            evaluations=int(used or 0),
        )

    def _version(self, template: QATemplate, data: TemplateInput, number: int) -> QATemplateVersion:
        return QATemplateVersion(
            organization_id=self.org_id,
            template_id=template.id,
            version=number,
            name=data.name,
            criteria=[c.model_dump() for c in data.criteria],
            max_score=sum(c.max_points for c in data.criteria),
            critical_fail_mode=data.critical_fail_mode,
            cap_percent=data.cap_percent,
            created_by_id=self.principal.user_id,
        )

    async def list(self, status: str | None) -> list[TemplateResponse]:
        self._require(P.QA_TEMPLATES_READ)
        stmt = select(QATemplate).where(QATemplate.organization_id == self.org_id)
        if status:
            stmt = stmt.where(QATemplate.status == status)
        templates = await self.session.scalars(
            stmt.order_by(QATemplate.is_default.desc(), QATemplate.name)
        )
        return [await self._response(t, with_versions=False) for t in templates]

    async def get(self, template_id: uuid.UUID) -> TemplateResponse:
        self._require(P.QA_TEMPLATES_READ)
        return await self._response(await self._get(template_id), with_versions=True)

    async def _commit_names(self) -> None:
        try:
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            if "uq_qa_templates_org_name_active" in str(exc.orig):
                raise ConflictError(
                    "An active scorecard with this name already exists.", code="template_name_taken"
                ) from exc
            raise

    async def create(self, data: TemplateInput) -> TemplateResponse:
        self._require(P.QA_TEMPLATES_MANAGE)
        has_default = await self.session.scalar(
            select(func.count())
            .select_from(QATemplate)
            .where(QATemplate.organization_id == self.org_id, QATemplate.is_default.is_(True))
        )
        template = QATemplate(
            organization_id=self.org_id,
            name=data.name,
            description=data.description,
            is_default=not has_default,  # the first scorecard becomes the default
            current_version=1,
            created_by_id=self.principal.user_id,
        )
        self.session.add(template)
        try:
            await self.session.flush()
        except IntegrityError:
            await self.session.rollback()
            raise ConflictError(
                "An active scorecard with this name already exists.", code="template_name_taken"
            ) from None
        self.session.add(self._version(template, data, 1))
        self._audit("qa_template.created", template.id, {"criteria": len(data.criteria)})
        await self._commit_names()
        await self.session.refresh(template)
        return await self.get(template.id)

    async def update(self, template_id: uuid.UUID, data: TemplateInput) -> TemplateResponse:
        """Save as a new version. Earlier versions, and the evaluations that used them, stay."""
        self._require(P.QA_TEMPLATES_MANAGE)
        template = await self._get(template_id, for_update=True)
        if template.status != TemplateStatus.ACTIVE.value:
            raise ConflictError(
                "Restore this scorecard before editing it.", code="template_archived"
            )
        number = template.current_version + 1
        self.session.add(self._version(template, data, number))
        template.current_version = number
        template.name = data.name
        template.description = data.description
        self._audit("qa_template.versioned", template.id, {"version": number})
        await self._commit_names()
        await self.session.refresh(template)
        return await self.get(template.id)

    async def set_default(self, template_id: uuid.UUID) -> TemplateResponse:
        self._require(P.QA_TEMPLATES_MANAGE)
        template = await self._get(template_id, for_update=True)
        if template.status != TemplateStatus.ACTIVE.value:
            raise ConflictError(
                "Only an active scorecard can be the default.", code="template_archived"
            )
        await self.session.execute(
            update(QATemplate)
            .where(QATemplate.organization_id == self.org_id, QATemplate.id != template.id)
            .values(is_default=False)
        )
        template.is_default = True
        self._audit("qa_template.default_set", template.id, {})
        await self.session.commit()
        await self.session.refresh(template)
        return await self.get(template.id)

    async def archive(self, template_id: uuid.UUID) -> TemplateResponse:
        self._require(P.QA_TEMPLATES_MANAGE)
        template = await self._get(template_id, for_update=True)
        was_default = template.is_default
        template.status = TemplateStatus.ARCHIVED.value
        template.is_default = False  # without a default, new calls aren't scored automatically
        self._audit("qa_template.archived", template.id, {"was_default": was_default})
        await self.session.commit()
        await self.session.refresh(template)
        return await self.get(template.id)

    async def unarchive(self, template_id: uuid.UUID) -> TemplateResponse:
        self._require(P.QA_TEMPLATES_MANAGE)
        template = await self._get(template_id, for_update=True)
        template.status = TemplateStatus.ACTIVE.value
        self._audit("qa_template.unarchived", template.id, {})
        await self._commit_names()
        await self.session.refresh(template)
        return await self.get(template.id)
