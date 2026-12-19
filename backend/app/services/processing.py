"""Background processing jobs (run by Celery workers, or inline in tests).

A job row is the source of truth; Celery messages only say "look at job X". That gives:

* **No double work.** A worker *claims* a job in a short transaction (row lock, status
  ``running``, attempt counted). A duplicate message for a running or finished job is ignored.
* **No lost work.** A job whose message was lost, or whose worker died, is dispatched again by
  the maintenance sweep (``app.services.maintenance``).
* **Bounded retries.** Transient failures (storage, database, ffprobe unavailable) retry with
  exponential backoff and jitter up to ``max_attempts``. A *rejection* (the file itself is bad)
  is final at once and tells the user why.

Slow steps (copying, probing, hashing) run outside any database transaction.
"""

from __future__ import annotations

import logging
import random
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.media import AUDIO_FORMATS, SNIFF_BYTES, sniff_audio_family
from app.core.tenancy import TenantContext, tenant_session
from app.integrations.media.ffprobe import ProbeError, probe_audio
from app.integrations.storage.base import ObjectStorage
from app.models import AuditLog, Call, ProcessingJob, Recording
from app.models.enums import CallStatus, JobKind, JobStatus, RecordingStatus
from app.services.plan_usage import allowance, minutes_used_this_month
from app.workers.dispatch import JobRef

logger = logging.getLogger(__name__)

PROBE_URL_TTL_SECONDS = 900


@dataclass(frozen=True, slots=True)
class JobContext:
    factory: async_sessionmaker[AsyncSession]
    storage: ObjectStorage
    settings: Settings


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
    async def run(self, ctx: JobContext, tenant: TenantContext, job_id: uuid.UUID) -> None: ...

    async def reject(
        self, ctx: JobContext, tenant: TenantContext, job_id: uuid.UUID, rejection: Rejection
    ) -> None: ...

    async def give_up(
        self, ctx: JobContext, tenant: TenantContext, job_id: uuid.UUID, error: str
    ) -> None: ...


def backoff_seconds(attempt: int) -> float:
    base: float = min(30 * 2 ** max(attempt - 1, 0), 900)
    return base * random.uniform(0.8, 1.2)  # noqa: S311 — jitter, not security


async def _lock_job(session: AsyncSession, job_id: uuid.UUID) -> ProcessingJob | None:
    result: ProcessingJob | None = await session.scalar(
        select(ProcessingJob).where(ProcessingJob.id == job_id).with_for_update(skip_locked=True)
    )
    return result


def _finish(job: ProcessingJob, status: JobStatus, code: str | None, message: str | None) -> None:
    job.status = status.value
    job.error_code = code
    job.error_message = message[:500] if message else None
    job.finished_at = datetime.now(UTC)


def _system_audit(session: AsyncSession, call: Call, action: str, details: dict[str, Any]) -> None:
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


async def run_job(ref: JobRef, ctx: JobContext) -> JobOutcome:
    tenant = TenantContext.for_tenant(ref.organization_id)
    now = datetime.now(UTC)
    async with tenant_session(ctx.factory, tenant) as session:
        job = await _lock_job(session, ref.job_id)
        if job is None:
            return JobOutcome("skipped")  # missing, or another worker holds it right now
        if job.status in (JobStatus.SUCCEEDED.value, JobStatus.FAILED.value):
            return JobOutcome("skipped")
        stuck_after = timedelta(minutes=ctx.settings.job_stuck_minutes)
        if (
            job.status == JobStatus.RUNNING.value
            and job.started_at is not None
            and job.started_at > now - stuck_after
        ):
            return JobOutcome("skipped")  # a duplicate message while a worker runs it
        job.status = JobStatus.RUNNING.value
        job.attempts += 1
        job.started_at = now
        attempt, max_attempts, kind = job.attempts, job.max_attempts, job.kind
        await session.commit()

    handler = HANDLERS[kind]
    log = {"job_id": str(ref.job_id), "kind": kind, "attempt": attempt}
    try:
        await handler.run(ctx, tenant, ref.job_id)
    except Rejection as rejection:
        logger.info("job_rejected", extra={**log, "code": rejection.code})
        await handler.reject(ctx, tenant, ref.job_id, rejection)
        return JobOutcome("rejected")
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"[:500]
        if attempt >= max_attempts:
            logger.error("job_failed", extra={**log, "error": error})
            await handler.give_up(ctx, tenant, ref.job_id, error)
            return JobOutcome("failed")
        delay = backoff_seconds(attempt)
        logger.warning("job_retry", extra={**log, "error": error, "retry_in_s": round(delay)})
        async with tenant_session(ctx.factory, tenant) as session:
            job = await _lock_job(session, ref.job_id)
            if job is not None and job.status == JobStatus.RUNNING.value:
                job.status = JobStatus.PENDING.value
                job.error_code = "transient_error"
                job.error_message = error
                job.enqueued_at = datetime.now(UTC) + timedelta(seconds=delay)
                await session.commit()
        return JobOutcome("retry", retry_after=delay)
    logger.info("job_succeeded", extra=log)
    return JobOutcome("succeeded")


# --- Recording validation (REC-03, REC-10, plan minutes) ----------------------------------


@dataclass(slots=True)
class _Measured:
    container_format: str
    codec: str | None
    channels: int | None
    sample_rate: int | None
    bit_rate: int | None
    duration: Decimal
    sha256: str
    size: int
    extra: dict[str, Any] = field(default_factory=dict)


class ValidateRecording:
    """Copy the upload to its final key, then check it really is acceptable audio."""

    async def _load(
        self, session: AsyncSession, job_id: uuid.UUID, *, lock: bool = False
    ) -> tuple[ProcessingJob, Call, Recording | None]:
        job_stmt = select(ProcessingJob).where(ProcessingJob.id == job_id)
        job = (await session.scalars(job_stmt.with_for_update() if lock else job_stmt)).one()
        call_stmt = select(Call).where(Call.id == job.call_id)
        rec_stmt = select(Recording).where(Recording.call_id == job.call_id)
        if lock:
            call_stmt, rec_stmt = call_stmt.with_for_update(), rec_stmt.with_for_update()
        call = (await session.scalars(call_stmt)).one()
        recording = await session.scalar(rec_stmt)
        return job, call, recording

    async def run(self, ctx: JobContext, tenant: TenantContext, job_id: uuid.UUID) -> None:
        storage, settings = ctx.storage, ctx.settings
        async with tenant_session(ctx.factory, tenant) as session:
            job, call, rec = await self._load(session, job_id)
            if call.deleted_at is not None or rec is None or rec.status != RecordingStatus.UPLOADED:
                _finish(job, JobStatus.SUCCEEDED, "nothing_to_do", None)
                await session.commit()
                return
            ext, upload_key, final_key = rec.file_extension, rec.upload_key, rec.storage_key
            expected_size = rec.size_bytes
        fmt = AUDIO_FORMATS[ext]

        # 1. Move the upload to a key no browser can write to (idempotent on retry).
        if await storage.head(final_key) is None:
            if await storage.head(upload_key) is None:
                raise Rejection("upload_missing", "The uploaded file is no longer available.")
            await storage.copy(upload_key, final_key)
        await storage.delete(upload_key)

        # 2. The copy must still be what /complete checked: same size, same signature.
        info = await storage.head(final_key)
        if info is None:
            raise RuntimeError("the copied recording disappeared")
        if expected_size is not None and info.size != expected_size:
            raise Rejection(
                "modified_after_upload",
                "The file changed after it was uploaded. Please upload it again.",
            )
        family = sniff_audio_family(await storage.read_range(final_key, 0, SNIFF_BYTES))
        if family != fmt.family:
            raise Rejection(
                "modified_after_upload",
                "The file changed after it was uploaded. Please upload it again.",
            )

        # 3. ffprobe through a short-lived internal URL.
        url = await storage.presign_get(final_key, PROBE_URL_TTL_SECONDS, internal=True)
        try:
            probe = await probe_audio(
                url,
                ffprobe_path=settings.ffprobe_path,
                timeout_seconds=settings.ffprobe_timeout_seconds,
            )
        except ProbeError as exc:
            raise Rejection(
                "invalid_audio", "This file couldn't be read as audio.", {"reason": str(exc)}
            ) from exc
        if probe.audio_streams == 0:
            raise Rejection("no_audio", "This file has no audio track.")
        if probe.video_streams > 0:
            raise Rejection("contains_video", "Video files aren't accepted. Upload the audio only.")
        if not probe.format_names & fmt.ffprobe_names:
            raise Rejection(
                "format_mismatch",
                f"The file's content doesn't match its .{ext} extension.",
                {"detected": sorted(probe.format_names)},
            )
        if probe.duration_seconds is None or probe.duration_seconds <= 0:
            raise Rejection("invalid_duration", "The length of this recording couldn't be read.")
        max_seconds = settings.max_call_duration_minutes * 60
        if probe.duration_seconds > max_seconds:
            raise Rejection(
                "too_long",
                f"Recordings can be at most {settings.max_call_duration_minutes} minutes long.",
                {"duration_seconds": str(probe.duration_seconds)},
            )

        # 4. Content hash for duplicate detection (streams; constant memory).
        digest, size = await storage.sha256(final_key)
        measured = _Measured(
            container_format=",".join(sorted(probe.format_names))[:64],
            codec=probe.codec,
            channels=probe.channels,
            sample_rate=probe.sample_rate,
            bit_rate=probe.bit_rate,
            duration=probe.duration_seconds,
            sha256=digest,
            size=size,
        )
        await self._accept(ctx, tenant, job_id, measured)

    async def _accept(
        self, ctx: JobContext, tenant: TenantContext, job_id: uuid.UUID, m: _Measured
    ) -> None:
        async with tenant_session(ctx.factory, tenant) as session:
            job, call, rec = await self._load(session, job_id, lock=True)
            if rec is None or call.deleted_at is not None:
                # Deleted while we worked: the deletion already removed the audio.
                _finish(job, JobStatus.SUCCEEDED, "nothing_to_do", None)
                await session.commit()
                return
            duplicate = await session.scalar(
                select(Recording.call_id)
                .join(Call, Call.id == Recording.call_id)
                .where(
                    Recording.sha256 == m.sha256,
                    Recording.status == RecordingStatus.VERIFIED.value,
                    Recording.id != rec.id,
                    Call.deleted_at.is_(None),
                )
            )
            if duplicate is not None:
                raise Rejection(
                    "duplicate_recording",
                    "This recording has already been uploaded.",
                    {"existing_call_id": str(duplicate)},
                )
            limits = await allowance(session, call.organization_id)
            if limits.monthly_minutes is not None:
                used = await minutes_used_this_month(session, call.organization_id)
                if used + m.duration / 60 > limits.monthly_minutes:
                    raise Rejection(
                        "monthly_minutes_exceeded",
                        "This recording would exceed your plan's minutes for this month.",
                        {
                            "monthly_minutes": limits.monthly_minutes,
                            "used_minutes": str(used.quantize(Decimal("0.1"))),
                        },
                    )
            now = datetime.now(UTC)
            rec.status = RecordingStatus.VERIFIED.value
            rec.sha256 = m.sha256
            rec.container_format = m.container_format
            rec.codec = m.codec[:32] if m.codec else None
            rec.channels = m.channels
            rec.sample_rate = m.sample_rate
            rec.bit_rate = m.bit_rate
            rec.duration_seconds = m.duration
            rec.verified_at = now
            call.duration_seconds = m.duration
            call.status = CallStatus.QUEUED.value  # waits for transcription (Phase 6)
            _finish(job, JobStatus.SUCCEEDED, None, None)
            _system_audit(
                session,
                call,
                "call.validated",
                {"duration_seconds": str(m.duration), "format": m.container_format},
            )
            try:
                await session.commit()
            except IntegrityError as exc:
                # Two copies of the same audio validated at the same moment.
                await session.rollback()
                if "uq_recordings_org_sha256_verified" in str(exc.orig):
                    raise Rejection(
                        "duplicate_recording", "This recording has already been uploaded."
                    ) from exc
                raise

    async def reject(
        self, ctx: JobContext, tenant: TenantContext, job_id: uuid.UUID, rejection: Rejection
    ) -> None:
        await self._close(
            ctx,
            tenant,
            job_id,
            code=rejection.code,
            message=rejection.message,
            details=rejection.details,
            purge_reason="rejected",
        )

    async def give_up(
        self, ctx: JobContext, tenant: TenantContext, job_id: uuid.UUID, error: str
    ) -> None:
        await self._close(
            ctx,
            tenant,
            job_id,
            code="processing_failed",
            message="We couldn't process this recording. Please upload it again.",
            details={},
            purge_reason="processing_failed",
            job_error=error,
        )

    async def _close(
        self,
        ctx: JobContext,
        tenant: TenantContext,
        job_id: uuid.UUID,
        *,
        code: str,
        message: str,
        details: dict[str, Any],
        purge_reason: str,
        job_error: str | None = None,
    ) -> None:
        """Fail the call, delete its audio and finish the job."""
        async with tenant_session(ctx.factory, tenant) as session:
            job, call, rec = await self._load(session, job_id, lock=True)
            keys: list[str] = []
            # Never delete audio that is verified (e.g. a duplicate message after success).
            if rec is not None and rec.status != RecordingStatus.VERIFIED.value:
                keys = [rec.storage_key, rec.upload_key]
                rec.status = RecordingStatus.REJECTED.value
                rec.purged_at = datetime.now(UTC)
                rec.purge_reason = purge_reason
            if call.status != CallStatus.QUEUED.value:
                call.status = CallStatus.FAILED.value
                call.failure_code = code
                call.failure_message = message
                call.failure_details = details or None
            _finish(job, JobStatus.FAILED, code, job_error or message)
            _system_audit(session, call, "call.rejected", {"code": code})
            await session.commit()
        for key in keys:
            try:
                await ctx.storage.delete(key)
            except Exception:  # the staging sweep and retention retry later
                logger.exception("recording_delete_failed", extra={"job_id": str(job_id)})


HANDLERS: dict[str, JobHandler] = {JobKind.VALIDATE_RECORDING.value: ValidateRecording()}
