"""The background analysis job (Phase 7.11): runs after transcription, on the ``llm`` queue.

1. Uses the **active analysis profile** chosen in the platform's AI settings.
2. Reads the call's current transcript and the organization's analysis settings (intents,
   tracked phrases), and runs the analyzer: one repair attempt for an unusable answer.
3. Stores the insight (replacing an earlier one) and moves the call to ``analyzed``.

Failures never mark the call itself failed: its transcript is still good. The call stays
``transcribed`` with the reason recorded, and can be analysed again.

* No model selected, or a missing / rejected key: the call waits and is picked up automatically
  once the setting is fixed (``queue_waiting_analyses``).
* An unusable answer after the repair attempt, a refused request, or a transcript too long for
  the model: the reason is recorded; "Analyse again" is offered.
* Timeouts, rate limits and outages: retried with backoff by the job framework.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.tenancy import TenantContext, tenant_session
from app.integrations.llm.base import LLMConfigError, LLMOutputError, LLMPermanentError
from app.integrations.llm.registry import build_llm_provider
from app.models import Call, Organization, ProcessingJob, Transcript, TranscriptSegment
from app.models.enums import CallStatus, JobKind, JobStatus
from app.schemas.organization import OrganizationSettings
from app.services.ai_settings import load_analysis_settings
from app.services.analysis.analyzer import (
    AnalysisContext,
    AnalysisOutputError,
    analyze_transcript,
    store_insight,
)
from app.services.analysis.transcript import SegmentLine, TranscriptTooLongError
from app.services.jobs import JobContext, Rejection, finish_job, system_audit
from app.services.qa.job import create_evaluation_job
from app.workers.dispatch import JobRef

logger = logging.getLogger(__name__)

NOT_CONFIGURED = "analysis_not_configured"
CONFIG_ERROR = "analysis_config_error"
WAIT_CODES = (NOT_CONFIGURED, CONFIG_ERROR)  # fixable in settings: the call waits
_RETRY_WAITING_AFTER = timedelta(minutes=30)


async def create_analysis_job(
    session: AsyncSession, call: Call, settings: Settings
) -> JobRef | None:
    """Queue an analysis for ``call`` in the caller's transaction, if a model is selected."""
    if (await load_analysis_settings(session)).active() is None:
        return None
    previous = await session.scalar(
        select(func.count())
        .select_from(ProcessingJob)
        .where(ProcessingJob.call_id == call.id, ProcessingJob.kind == JobKind.ANALYZE_CALL.value)
    )
    job = ProcessingJob(
        organization_id=call.organization_id,
        call_id=call.id,
        kind=JobKind.ANALYZE_CALL.value,
        status=JobStatus.PENDING.value,
        idempotency_key=f"{JobKind.ANALYZE_CALL.value}:{call.id}:{int(previous or 0) + 1}",
        max_attempts=settings.job_max_attempts,
        enqueued_at=datetime.now(UTC),
    )
    session.add(job)
    await session.flush()
    return JobRef(job.id, call.organization_id, job.kind)


class AnalyzeCall:
    async def _load(
        self, session: AsyncSession, job_id: uuid.UUID
    ) -> tuple[ProcessingJob, Call, Transcript | None]:
        job = (
            await session.scalars(
                select(ProcessingJob).where(ProcessingJob.id == job_id).with_for_update()
            )
        ).one()
        call = (
            await session.scalars(select(Call).where(Call.id == job.call_id).with_for_update())
        ).one()
        transcript = await session.scalar(select(Transcript).where(Transcript.call_id == call.id))
        return job, call, transcript

    async def run(
        self, ctx: JobContext, tenant: TenantContext, job_id: uuid.UUID
    ) -> list[JobRef] | None:
        async with tenant_session(ctx.factory, tenant) as session:
            job, call, transcript = await self._load(session, job_id)
            if call.deleted_at is not None or transcript is None:
                finish_job(job, JobStatus.SUCCEEDED, "nothing_to_do", None)
                await session.commit()
                return None
            profile = (await load_analysis_settings(session)).active()
            if profile is None:
                raise Rejection(
                    NOT_CONFIGURED,
                    "No analysis model is selected yet. A platform admin chooses one in AI "
                    "settings; waiting calls are then analysed automatically.",
                )
            raw = await session.scalar(
                select(Organization.settings).where(Organization.id == call.organization_id)
            )
            org = OrganizationSettings.model_validate(raw or {})
            segments = await session.scalars(
                select(TranscriptSegment)
                .where(TranscriptSegment.transcript_id == transcript.id)
                .order_by(TranscriptSegment.idx)
            )
            lines = [SegmentLine(s.idx, s.speaker, s.start_ms, s.text, s.end_ms) for s in segments]
            transcript_id = transcript.id
            call.status = CallStatus.ANALYZING.value
            await session.commit()

        try:
            provider = build_llm_provider(profile, environment=ctx.settings.environment)
            outcome = await analyze_transcript(
                lines, profile, provider, AnalysisContext(org.intent_taxonomy, org.tracked_phrases)
            )
        except LLMConfigError as exc:
            raise Rejection(CONFIG_ERROR, str(exc)) from exc
        except TranscriptTooLongError as exc:
            raise Rejection("transcript_too_long", str(exc)) from exc
        except (AnalysisOutputError, LLMOutputError) as exc:
            raise Rejection(
                "analysis_invalid_output",
                "The analysis model's answer couldn't be used, even after asking it to correct "
                f"it ({exc}).",
            ) from exc
        except LLMPermanentError as exc:
            raise Rejection("analysis_failed", str(exc)) from exc

        async with tenant_session(ctx.factory, tenant) as session:
            job, call, transcript = await self._load(session, job_id)
            if call.deleted_at is not None or transcript is None or transcript.id != transcript_id:
                # Deleted, or re-transcribed meanwhile: this analysis is of a stale transcript.
                finish_job(job, JobStatus.SUCCEEDED, "stale_transcript", None)
                await session.commit()
                return None
            await store_insight(
                session,
                call=call,
                transcript=transcript,
                outcome=outcome,
                profile=profile,
                provider_name=provider.name,
            )
            call.status = CallStatus.ANALYZED.value
            call.failure_code = call.failure_message = None
            call.failure_details = None
            finish_job(job, JobStatus.SUCCEEDED, None, None)
            # Phase 8: score it against the default scorecard next (if one is set).
            follow_up = await create_evaluation_job(session, call, ctx.settings)
            system_audit(
                session,
                call,
                "call.analyzed",
                {
                    "profile": profile.name,
                    "model": outcome.model,
                    "test_data": outcome.is_test,
                    "repaired": outcome.result["repaired"],
                    "evidence_dropped": outcome.evidence_dropped,
                },
            )
            await session.commit()
        return [follow_up] if follow_up else []

    async def reject(
        self, ctx: JobContext, tenant: TenantContext, job_id: uuid.UUID, rejection: Rejection
    ) -> None:
        async with tenant_session(ctx.factory, tenant) as session:
            job, call, _ = await self._load(session, job_id)
            # The transcript is still good: never mark the call itself failed.
            if call.status == CallStatus.ANALYZING.value:
                call.status = CallStatus.TRANSCRIBED.value
            if rejection.code not in WAIT_CODES:
                call.failure_code = rejection.code
                call.failure_message = rejection.message[:500]
            finish_job(job, JobStatus.FAILED, rejection.code, rejection.message)
            system_audit(session, call, "call.analysis_failed", {"code": rejection.code})
            await session.commit()

    async def give_up(
        self, ctx: JobContext, tenant: TenantContext, job_id: uuid.UUID, error: str
    ) -> None:
        await self.reject(
            ctx,
            tenant,
            job_id,
            Rejection(
                "analysis_failed",
                "We couldn't analyse this call after several attempts. Try Analyse again.",
            ),
        )


async def queue_waiting_analyses(
    session: AsyncSession, settings: Settings, *, limit: int = 100
) -> list[JobRef]:
    """Transcribed calls with no analysis yet, or held back only by a configuration problem:
    queue them (platform context). Calls whose analysis failed for a real reason are left for
    a person to retry; each call is retried at most every 30 minutes."""
    if (await load_analysis_settings(session)).active() is None:
        return []
    recent = datetime.now(UTC) - _RETRY_WAITING_AFTER
    analyze = ProcessingJob.kind == JobKind.ANALYZE_CALL.value
    blocked = (
        select(ProcessingJob.call_id)
        .where(
            analyze,
            ProcessingJob.status.in_((JobStatus.PENDING.value, JobStatus.RUNNING.value))
            | (ProcessingJob.created_at > recent)
            | (
                (ProcessingJob.status == JobStatus.FAILED.value)
                & ProcessingJob.error_code.not_in(WAIT_CODES)
            ),
        )
        .scalar_subquery()
    )
    calls = await session.scalars(
        select(Call)
        .join(Transcript, Transcript.call_id == Call.id)
        .where(
            Call.status == CallStatus.TRANSCRIBED.value,
            Call.deleted_at.is_(None),
            Call.id.not_in(blocked),
        )
        .order_by(Call.created_at)
        .limit(limit)
    )
    refs = []
    for call in calls:
        ref = await create_analysis_job(session, call, settings)
        if ref:
            refs.append(ref)
    return refs
