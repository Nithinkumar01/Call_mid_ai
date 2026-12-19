"""Scheduled maintenance (Celery beat). Each task is safe to run twice or concurrently.

These run across organizations, so they use the platform context (RLS's platform branch);
every statement still names the rows it touches explicitly.

* ``dispatch_pending_jobs``   — no lost work: re-dispatch jobs whose message was lost, and
  reset jobs whose worker died.
* ``expire_abandoned_uploads`` — uploads never completed are failed and their staging objects
  removed; staging objects left behind after validation are removed once their upload links
  have expired.
* ``apply_retention``         — REC-07: delete audio older than each organization's
  ``retention_days_audio``. The call's metadata stays; the recording becomes ``purged``.
  Transcripts don't exist until Phase 6, so transcript retention has nothing to delete yet.
* ``cleanup_sessions``        — delete sessions and one-time tokens long past expiry.
"""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.tenancy import TenantContext, tenant_session
from app.integrations.storage.base import ObjectStorage
from app.models import (
    AuditLog,
    Call,
    Organization,
    PasswordResetToken,
    ProcessingJob,
    Recording,
    UserSession,
)
from app.models.enums import CallStatus, JobStatus, RecordingStatus
from app.services.processing import HANDLERS, JobContext
from app.workers.dispatch import JobRef, TaskDispatcher

logger = logging.getLogger(__name__)

BATCH = 200
LOST_MESSAGE_AFTER = timedelta(minutes=10)


@dataclass(frozen=True, slots=True)
class MaintenanceContext:
    factory: async_sessionmaker[AsyncSession]
    storage: ObjectStorage
    settings: Settings
    dispatcher: TaskDispatcher


async def dispatch_pending_jobs(ctx: MaintenanceContext) -> dict[str, int]:
    now = datetime.now(UTC)
    stuck_before = now - timedelta(minutes=ctx.settings.job_stuck_minutes)
    to_dispatch: list[JobRef] = []
    exhausted: list[JobRef] = []
    async with tenant_session(ctx.factory, TenantContext.for_platform_admin()) as session:
        jobs = await session.scalars(
            select(ProcessingJob)
            .where(
                or_(
                    (ProcessingJob.status == JobStatus.PENDING.value)
                    & (
                        ProcessingJob.enqueued_at.is_(None)
                        | (ProcessingJob.enqueued_at < now - LOST_MESSAGE_AFTER)
                    ),
                    (ProcessingJob.status == JobStatus.RUNNING.value)
                    & (ProcessingJob.started_at < stuck_before),
                )
            )
            .order_by(ProcessingJob.updated_at)
            .limit(BATCH)
            .with_for_update(skip_locked=True)
        )
        for job in jobs:
            ref = JobRef(job.id, job.organization_id, job.kind)
            if job.status == JobStatus.RUNNING.value and job.attempts >= job.max_attempts:
                exhausted.append(ref)
                continue
            job.status = JobStatus.PENDING.value
            job.enqueued_at = now
            to_dispatch.append(ref)
        await session.commit()
    job_ctx = JobContext(ctx.factory, ctx.storage, ctx.settings)
    for ref in exhausted:
        await HANDLERS[ref.kind].give_up(
            job_ctx,
            TenantContext.for_tenant(ref.organization_id),
            ref.job_id,
            "worker stopped responding on the final attempt",
        )
    for ref in to_dispatch:
        await ctx.dispatcher.job(ref)
    result = {"dispatched": len(to_dispatch), "failed": len(exhausted)}
    if to_dispatch or exhausted:
        logger.info("pending_jobs_swept", extra=result)
    return result


async def expire_abandoned_uploads(ctx: MaintenanceContext) -> dict[str, int]:
    now = datetime.now(UTC)
    abandoned_before = now - timedelta(hours=ctx.settings.upload_abandon_hours)
    expired = cleaned = 0
    async with tenant_session(ctx.factory, TenantContext.for_platform_admin()) as session:
        rows = (
            await session.execute(
                select(Recording, Call)
                .join(Call, Call.id == Recording.call_id)
                .where(
                    Recording.status == RecordingStatus.PENDING.value,
                    Recording.created_at < abandoned_before,
                )
                .limit(BATCH)
                .with_for_update(skip_locked=True)
            )
        ).all()
        for recording, call in rows:
            if recording.multipart_upload_id:
                await ctx.storage.abort_multipart(
                    recording.upload_key, recording.multipart_upload_id
                )
                recording.multipart_upload_id = None
            await ctx.storage.delete(recording.upload_key)
            recording.status = RecordingStatus.REJECTED.value
            recording.purged_at = now
            recording.purge_reason = "abandoned"
            recording.upload_key_cleaned_at = now
            if call.status == CallStatus.UPLOADING.value:
                call.status = CallStatus.FAILED.value
                call.failure_code = "upload_abandoned"
                call.failure_message = "The upload was never finished."
            expired += 1

        # Signed upload URLs can't be revoked: a client could still write to a staging key until
        # its URL expires. Once it has, remove anything left there.
        leftovers = await session.scalars(
            select(Recording)
            .where(
                Recording.status != RecordingStatus.PENDING.value,
                Recording.upload_key_cleaned_at.is_(None),
                Recording.upload_expires_at < now,
            )
            .limit(BATCH)
            .with_for_update(skip_locked=True)
        )
        for recording in leftovers:
            await ctx.storage.delete(recording.upload_key)
            recording.upload_key_cleaned_at = now
            cleaned += 1
        await session.commit()
    result = {"expired": expired, "staging_cleaned": cleaned}
    if expired or cleaned:
        logger.info("uploads_swept", extra=result)
    return result


async def apply_retention(ctx: MaintenanceContext) -> dict[str, int]:
    now = datetime.now(UTC)
    purged: Counter[str] = Counter()
    async with tenant_session(ctx.factory, TenantContext.for_platform_admin()) as session:
        cutoff = func.now() - func.make_interval(0, 0, 0, Organization.retention_days_audio)
        recordings = await session.scalars(
            select(Recording)
            .join(Organization, Organization.id == Recording.organization_id)
            .where(
                Recording.status == RecordingStatus.VERIFIED.value,
                Recording.verified_at < cutoff,
            )
            .order_by(Recording.verified_at)
            .limit(BATCH)
            .with_for_update(of=Recording, skip_locked=True)
        )
        for recording in recordings:
            # Delete first: if storage fails the row stays verified and the next run retries.
            await ctx.storage.delete(recording.storage_key)
            recording.status = RecordingStatus.PURGED.value
            recording.purged_at = now
            recording.purge_reason = "retention"
            purged[str(recording.organization_id)] += 1
        for org_id, count in purged.items():
            session.add(
                AuditLog(
                    organization_id=org_id,
                    actor_user_id=None,
                    actor_type="system",
                    action="recording.retention_purged",
                    resource_type="organization",
                    resource_id=org_id,
                    details={"recordings": count},
                )
            )
        await session.commit()
    total = sum(purged.values())
    if total:
        logger.info("retention_applied", extra={"recordings": total, "organizations": len(purged)})
    return {"recordings_purged": total, "transcripts_purged": 0}


async def cleanup_sessions(ctx: MaintenanceContext) -> dict[str, int]:
    """Sessions expired more than ``session_cleanup_days`` ago can no longer be used, so reuse
    detection doesn't need them either."""
    cutoff = datetime.now(UTC) - timedelta(days=ctx.settings.session_cleanup_days)
    async with tenant_session(ctx.factory, TenantContext.for_platform_admin()) as session:
        sessions = await session.execute(delete(UserSession).where(UserSession.expires_at < cutoff))
        tokens = await session.execute(
            delete(PasswordResetToken).where(PasswordResetToken.expires_at < cutoff)
        )
        await session.commit()
    result = {
        "sessions": int(sessions.rowcount or 0),  # type: ignore[attr-defined]
        "tokens": int(tokens.rowcount or 0),  # type: ignore[attr-defined]
    }
    logger.info("sessions_cleaned", extra=result)
    return result
