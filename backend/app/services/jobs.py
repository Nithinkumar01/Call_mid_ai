"""Shared building blocks of background jobs (used by every job handler)."""

from __future__ import annotations

import random
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.tenancy import TenantContext
from app.integrations.storage.base import ObjectStorage
from app.models import AuditLog, Call, ProcessingJob
from app.models.enums import JobStatus
from app.workers.dispatch import JobRef, TaskDispatcher


@dataclass(frozen=True, slots=True)
class JobContext:
    factory: async_sessionmaker[AsyncSession]
    storage: ObjectStorage
    settings: Settings
    # Dispatches follow-up jobs (e.g. transcription after validation). Without one, follow-ups
    # stay pending and the maintenance sweep dispatches them.
    dispatcher: TaskDispatcher | None = None


@dataclass(frozen=True, slots=True)
class JobOutcome:
    status: str  # succeeded | rejected | retry | failed | skipped
    retry_after: float | None = None


class Rejection(Exception):  # noqa: N818 — a domain outcome, not an error in our code
    """The input itself is unacceptable. Final: retrying can't help."""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


class JobHandler(Protocol):
    async def run(
        self, ctx: JobContext, tenant: TenantContext, job_id: uuid.UUID
    ) -> list[JobRef] | None:
        """Do the work; return follow-up jobs created in the same transaction, if any."""

    async def reject(
        self, ctx: JobContext, tenant: TenantContext, job_id: uuid.UUID, rejection: Rejection
    ) -> None: ...

    async def give_up(
        self, ctx: JobContext, tenant: TenantContext, job_id: uuid.UUID, error: str
    ) -> None: ...


def backoff_seconds(attempt: int) -> float:
    base: float = min(30 * 2 ** max(attempt - 1, 0), 900)
    return base * random.uniform(0.8, 1.2)  # noqa: S311 — jitter, not security


async def lock_job(session: AsyncSession, job_id: uuid.UUID) -> ProcessingJob | None:
    result: ProcessingJob | None = await session.scalar(
        select(ProcessingJob).where(ProcessingJob.id == job_id).with_for_update(skip_locked=True)
    )
    return result


def finish_job(
    job: ProcessingJob, status: JobStatus, code: str | None, message: str | None
) -> None:
    job.status = status.value
    job.error_code = code
    job.error_message = message[:500] if message else None
    job.finished_at = datetime.now(UTC)


def system_audit(session: AsyncSession, call: Call, action: str, details: dict[str, Any]) -> None:
    session.add(
        AuditLog(
            organization_id=call.organization_id,
            actor_user_id=None,
            actor_type="system",
            action=action,
            resource_type="call",
            resource_id=str(call.id),
            details=details,
        )
    )
