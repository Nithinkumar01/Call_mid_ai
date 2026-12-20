"""Scheduled maintenance (Celery beat). Each task is safe to run twice or concurrently.

These run across organizations, so they use the platform context (RLS's platform branch);
every statement still names the rows it touches explicitly.

* ``dispatch_pending_jobs``   — no lost work: re-dispatch jobs whose message was lost, and
  reset jobs whose worker died.
* ``expire_abandoned_uploads`` — uploads never completed are failed and their staging objects
  removed; staging objects left behind after validation are removed once their upload links
  have expired.
* ``apply_retention``         — REC-07: delete audio older than each organization's
  ``retention_days_audio`` (the recording becomes ``purged``) and transcripts older than
  ``retention_days_transcript``. The call's metadata stays.
* ``queue_waiting_calls``     — calls waiting for transcription with no live job (validated
  before a model was selected, or held back by a configuration problem) are queued.
* ``queue_waiting_analyses``  — the same for transcribed calls waiting for AI analysis.
* ``queue_waiting_evaluations`` — the same for analysed calls waiting for QA scoring.
* ``deliver_notification_emails`` — sends the notification email outbox.
* ``check_plan_usage``, ``check_trials`` — plan-limit (80% / 100%) and trial-ending notices.
* ``cleanup_sessions``        — delete sessions and one-time tokens long past expiry.
"""

from __future__ import annotations

import logging
import uuid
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
    Transcript,
    UserSession,
)
from app.models.enums import CallStatus, JobStatus, RecordingStatus
from app.services import notifications, transcription
from app.services.analysis.job import queue_waiting_analyses as _waiting_analyses
from app.services.platform import expire_trials
from app.services.processing import HANDLERS, JobContext
from app.services.qa.job import queue_waiting_evaluations as _waiting_evaluations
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
        transcript_cutoff = func.now() - func.make_interval(
            0, 0, 0, Organization.retention_days_transcript
        )
        expired_transcripts = await session.scalars(
            select(Transcript)
            .join(Organization, Organization.id == Transcript.organization_id)
            .where(Transcript.created_at < transcript_cutoff)
            .limit(BATCH)
            .with_for_update(of=Transcript, skip_locked=True)
        )
        transcripts: Counter[str] = Counter()
        for transcript in expired_transcripts:
            transcripts[str(transcript.organization_id)] += 1
            await session.delete(transcript)  # segments go with it (ON DELETE CASCADE)
        for org_id in set(purged) | set(transcripts):
            count = purged[org_id]
            session.add(
                AuditLog(
                    organization_id=org_id,
                    actor_user_id=None,
                    actor_type="system",
                    action="recording.retention_purged",
                    resource_type="organization",
                    resource_id=org_id,
                    details={"recordings": count, "transcripts": transcripts[org_id]},
                )
            )
        await session.commit()
    result = {
        "recordings_purged": sum(purged.values()),
        "transcripts_purged": sum(transcripts.values()),
    }
    if any(result.values()):
        logger.info("retention_applied", extra=result)
    return result


async def queue_waiting_calls(ctx: MaintenanceContext) -> dict[str, int]:
    async with tenant_session(ctx.factory, TenantContext.for_platform_admin()) as session:
        refs = await transcription.queue_waiting_calls(session, ctx.settings)
        await session.commit()
    for ref in refs:
        await ctx.dispatcher.job(ref)
    if refs:
        logger.info("waiting_calls_queued", extra={"calls": len(refs)})
    return {"queued": len(refs)}


async def queue_waiting_analyses(ctx: MaintenanceContext) -> dict[str, int]:
    async with tenant_session(ctx.factory, TenantContext.for_platform_admin()) as session:
        refs = await _waiting_analyses(session, ctx.settings)
        await session.commit()
    for ref in refs:
        await ctx.dispatcher.job(ref)
    if refs:
        logger.info("waiting_analyses_queued", extra={"calls": len(refs)})
    return {"queued": len(refs)}


async def queue_waiting_evaluations(ctx: MaintenanceContext) -> dict[str, int]:
    async with tenant_session(ctx.factory, TenantContext.for_platform_admin()) as session:
        refs = await _waiting_evaluations(session, ctx.settings)
        await session.commit()
    for ref in refs:
        await ctx.dispatcher.job(ref)
    if refs:
        logger.info("waiting_evaluations_queued", extra={"calls": len(refs)})
    return {"queued": len(refs)}


async def deliver_notification_emails(ctx: MaintenanceContext) -> dict[str, int]:
    """Send pending notification emails (the outbox). A failed hand-off is retried on the next
    run, up to 5 times."""
    sent: list[uuid.UUID] = []
    failed: list[uuid.UUID] = []
    async with tenant_session(ctx.factory, TenantContext.for_platform_admin()) as session:
        for notification_id, message in await notifications.pending_emails(session, ctx.settings):
            try:
                await ctx.dispatcher.email(message)
                sent.append(notification_id)
            except Exception:
                logger.warning("notification_email_failed", extra={"id": str(notification_id)})
                failed.append(notification_id)
        await notifications.mark_emails(session, sent, failed)
        await session.commit()
    return {"sent": len(sent), "failed": len(failed)}


async def check_plan_usage(ctx: MaintenanceContext) -> dict[str, int]:
    async with tenant_session(ctx.factory, TenantContext.for_platform_admin()) as session:
        created = await notifications.check_usage(session)
        await session.commit()
    return {"notified": created}


async def check_trials(ctx: MaintenanceContext) -> dict[str, int]:
    async with tenant_session(ctx.factory, TenantContext.for_platform_admin()) as session:
        created = await notifications.check_trials(session)
        expired = await expire_trials(session)
        await session.commit()
    return {"notified": created, "expired": expired}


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
