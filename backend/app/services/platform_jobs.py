"""PLT-02: processing failure monitor for platform admins.

Lists jobs across organizations with their error class (no call content: only ids, kind,
status, error code and message). Retrying acts for the call's organization through the same
service methods an organization admin uses, so every business rule applies (reviewed
evaluations stay protected, a busy call is refused, a model must be configured). It is
audited with the platform admin as the actor.
"""

from __future__ import annotations

import dataclasses
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError
from app.core.permissions import P
from app.core.principal import Principal
from app.integrations.storage.base import ObjectStorage
from app.models import Call, Organization, ProcessingJob
from app.models.enums import JobKind, JobStatus
from app.repositories.base import Paginated
from app.schemas.common import PageParams
from app.services.audit import RequestMeta
from app.services.calls import CallService
from app.workers.dispatch import JobRef

RETRYABLE = {
    JobKind.TRANSCRIBE_CALL.value: "reprocess",
    JobKind.ANALYZE_CALL.value: "reanalyze",
    JobKind.EVALUATE_CALL.value: "reevaluate",
}


@dataclasses.dataclass(frozen=True, slots=True)
class JobRow:
    id: uuid.UUID
    organization_id: uuid.UUID
    organization_name: str
    call_id: uuid.UUID
    call_status: str
    kind: str
    status: str
    attempts: int
    error_code: str | None
    error_message: str | None
    created_at: datetime
    finished_at: datetime | None
    retryable: bool


class PlatformJobService:
    def __init__(
        self,
        session: AsyncSession,
        meta: RequestMeta,
        principal: Principal,
        storage: ObjectStorage,
        settings: Settings,
    ) -> None:
        if not principal.is_platform_admin or not principal.has(P.PLATFORM_JOBS_MANAGE):
            raise PermissionDeniedError()
        self.session, self.meta, self.principal = session, meta, principal
        self.storage, self.settings = storage, settings

    async def list(
        self,
        page: PageParams,
        *,
        status: str | None,
        kind: str | None,
        organization_id: uuid.UUID | None,
    ) -> tuple[Paginated[JobRow], dict[str, int]]:
        conditions: list[Any] = []
        if status:
            conditions.append(ProcessingJob.status == status)
        if kind:
            conditions.append(ProcessingJob.kind == kind)
        if organization_id:
            conditions.append(ProcessingJob.organization_id == organization_id)
        base = (
            select(ProcessingJob, Organization.name, Call.status)
            .join(Organization, Organization.id == ProcessingJob.organization_id)
            .join(Call, Call.id == ProcessingJob.call_id)
            .where(Call.deleted_at.is_(None), *conditions)
        )
        total = await self.session.scalar(select(func.count()).select_from(base.subquery()))
        rows = await self.session.execute(
            base.order_by(ProcessingJob.updated_at.desc(), ProcessingJob.id)
            .offset(page.offset)
            .limit(page.page_size)
        )
        found = rows.all()
        latest = await self._latest_per_call({job.call_id for job, _, _ in found})
        items = [
            JobRow(
                id=job.id,
                organization_id=job.organization_id,
                organization_name=name,
                call_id=job.call_id,
                call_status=call_status,
                kind=job.kind,
                status=job.status,
                attempts=job.attempts,
                error_code=job.error_code,
                error_message=job.error_message,
                created_at=job.created_at,
                finished_at=job.finished_at,
                retryable=job.status == JobStatus.FAILED.value
                and job.kind in RETRYABLE
                and latest.get(job.call_id) == job.id,
            )
            for job, name, call_status in found
        ]
        # Error classes of failed jobs, for the summary above the list.
        classes = await self.session.execute(
            select(ProcessingJob.error_code, func.count())
            .where(ProcessingJob.status == JobStatus.FAILED.value)
            .group_by(ProcessingJob.error_code)
        )
        summary = {str(code or "unknown"): int(n) for code, n in classes}
        return (
            Paginated(items=items, total=int(total or 0), page=page.page, page_size=page.page_size),
            summary,
        )

    async def _latest_per_call(self, call_ids: set[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
        """Only a call's most recent job may be retried (an older failure was superseded)."""
        if not call_ids:
            return {}
        ranked = (
            select(
                ProcessingJob.call_id,
                ProcessingJob.id,
                func.row_number()
                .over(partition_by=ProcessingJob.call_id, order_by=ProcessingJob.created_at.desc())
                .label("n"),
            )
            .where(ProcessingJob.call_id.in_(call_ids))
            .subquery()
        )
        rows = await self.session.execute(
            select(ranked.c.call_id, ranked.c.id).where(ranked.c.n == 1)
        )
        return {row[0]: row[1] for row in rows}

    async def retry(self, job_id: uuid.UUID) -> JobRef:
        job = await self.session.get(ProcessingJob, job_id)
        if job is None:
            raise NotFoundError("Job not found.")
        method = RETRYABLE.get(job.kind)
        if job.status != JobStatus.FAILED.value or method is None:
            raise ConflictError(
                "Only failed transcription, analysis or scoring jobs can be retried. A recording "
                "that failed validation must be uploaded again.",
                code="not_retryable",
            )
        if (await self._latest_per_call({job.call_id})).get(job.call_id) != job.id:
            raise ConflictError(
                "A newer job exists for this call; retry that one.", code="superseded"
            )
        # Act for the organization with only the permissions the retry needs.
        delegate = dataclasses.replace(
            self.principal,
            organization_id=job.organization_id,
            is_platform_admin=False,
            roles=frozenset({"org_admin"}),
            permissions=frozenset({P.CALLS_READ, P.CALLS_UPLOAD, P.EVALUATIONS_REVIEW}),
        )
        service = CallService(self.session, self.meta, delegate, self.storage, self.settings)
        restart = {
            "reprocess": service.reprocess,
            "reanalyze": service.reanalyze,
            "reevaluate": service.reevaluate,
        }[method]
        _, ref = await restart(job.call_id)
        return ref
