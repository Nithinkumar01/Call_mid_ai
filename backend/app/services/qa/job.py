"""The background QA evaluation job (Phase 8): runs after analysis, on the ``llm`` queue.

1. Uses the organization's **default scorecard** (its current version) and the platform's
   active analysis model.
2. Scores the current transcript (``evaluator.py``); code computes the totals.
3. Stores the evaluation and moves the call ``analyzed`` → ``evaluating`` → ``completed``.

* No default scorecard, or no analysis model selected: the call waits at ``analyzed`` and is
  picked up automatically once that's fixed (``queue_waiting_evaluations``).
* A human has already reviewed or finalized this call's evaluation: the AI never overwrites
  it. The job ends without changes; the call is ``completed``.
* An unusable answer after the repair attempt, or a refused request: the reason is recorded on
  the call, which stays ``analyzed``; "Evaluate again" is offered.
* Timeouts, rate limits and outages: retried with backoff by the job framework.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.tenancy import TenantContext, tenant_session
from app.integrations.llm.base import LLMConfigError, LLMOutputError, LLMPermanentError
from app.integrations.llm.registry import build_llm_provider
from app.models import (
    Call,
    Evaluation,
    EvaluationScore,
    ProcessingJob,
    QATemplate,
    QATemplateVersion,
    Transcript,
    TranscriptSegment,
)
from app.models.enums import CallStatus, EvaluationStatus, JobKind, JobStatus
from app.services.ai_settings import load_analysis_settings
from app.services.analysis.transcript import SegmentLine, TranscriptTooLongError
from app.services.jobs import JobContext, Rejection, finish_job, system_audit
from app.services.qa.evaluator import (
    QA_PROMPT_VERSION,
    EvaluationOutcome,
    EvaluationOutputError,
    evaluate_transcript,
)
from app.services.qa.templates import criteria_of, default_template
from app.workers.dispatch import JobRef

NOT_CONFIGURED = "qa_not_configured"
ANALYSIS_NOT_CONFIGURED = "analysis_not_configured"
CONFIG_ERROR = "analysis_config_error"
WAIT_CODES = (NOT_CONFIGURED, ANALYSIS_NOT_CONFIGURED, CONFIG_ERROR)
REVIEWED = (EvaluationStatus.IN_REVIEW.value, EvaluationStatus.FINALIZED.value)
_RETRY_WAITING_AFTER = timedelta(minutes=30)


async def reviewed_evaluation(session: AsyncSession, call_id: uuid.UUID) -> bool:
    """Whether a person has corrected or finalized an evaluation of this call. Their work is
    kept: re-transcribing, re-analysing or re-evaluating the call is then refused."""
    count = await session.scalar(
        select(func.count())
        .select_from(Evaluation)
        .where(Evaluation.call_id == call_id, Evaluation.status.in_(REVIEWED))
    )
    return bool(count)


async def create_evaluation_job(
    session: AsyncSession, call: Call, settings: Settings
) -> JobRef | None:
    """Queue a QA evaluation for ``call`` in the caller's transaction, if it can run."""
    if (await load_analysis_settings(session)).active() is None:
        return None
    if await default_template(session, call.organization_id) is None:
        return None
    previous = await session.scalar(
        select(func.count())
        .select_from(ProcessingJob)
        .where(ProcessingJob.call_id == call.id, ProcessingJob.kind == JobKind.EVALUATE_CALL.value)
    )
    job = ProcessingJob(
        organization_id=call.organization_id,
        call_id=call.id,
        kind=JobKind.EVALUATE_CALL.value,
        status=JobStatus.PENDING.value,
        idempotency_key=f"{JobKind.EVALUATE_CALL.value}:{call.id}:{int(previous or 0) + 1}",
        max_attempts=settings.job_max_attempts,
        enqueued_at=datetime.now(UTC),
    )
    session.add(job)
    await session.flush()
    return JobRef(job.id, call.organization_id, job.kind)


async def store_evaluation(
    session: AsyncSession,
    *,
    call: Call,
    transcript: Transcript,
    template: QATemplate,
    version: QATemplateVersion,
    outcome: EvaluationOutcome,
    profile_name: str,
    provider_name: str,
) -> Evaluation:
    """Insert, or replace the AI-only evaluation of this call against this scorecard."""
    evaluation = await session.scalar(
        select(Evaluation)
        .where(Evaluation.call_id == call.id, Evaluation.template_id == template.id)
        .with_for_update()
    )
    if evaluation is None:
        evaluation = Evaluation(
            organization_id=call.organization_id, call_id=call.id, template_id=template.id
        )
        session.add(evaluation)
    else:
        await session.execute(
            delete(EvaluationScore).where(EvaluationScore.evaluation_id == evaluation.id)
        )
    t = outcome.totals
    evaluation.template_version_id = version.id
    evaluation.transcript_id = transcript.id
    evaluation.status = EvaluationStatus.AI_COMPLETED.value
    evaluation.needs_review = outcome.needs_review
    evaluation.ai_points = evaluation.final_points = t.points
    evaluation.ai_max_points = evaluation.final_max_points = t.max_points
    evaluation.ai_percent = evaluation.final_percent = t.percent
    evaluation.ai_critical_failed = evaluation.final_critical_failed = t.critical_failed
    evaluation.reviewed_by_id = None
    evaluation.finalized_at = None
    evaluation.provider = provider_name
    evaluation.model = outcome.model[:128]
    evaluation.profile = profile_name
    evaluation.prompt_version = QA_PROMPT_VERSION
    evaluation.is_test_data = outcome.is_test
    evaluation.input_tokens = outcome.usage.input_tokens
    evaluation.output_tokens = outcome.usage.output_tokens
    evaluation.cost_usd_micros = outcome.cost_usd_micros
    evaluation.evidence_dropped = outcome.evidence_dropped
    await session.flush()
    session.add_all(
        EvaluationScore(
            organization_id=call.organization_id,
            evaluation_id=evaluation.id,
            criterion_key=s.key,
            ai_result=s.result,
            ai_points=s.points,
            ai_explanation=s.explanation,
            ai_evidence=s.evidence,
            final_result=s.result,
            final_points=s.points,
            overridden=False,
        )
        for s in outcome.scores
    )
    await session.flush()
    return evaluation


class EvaluateCall:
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
            if await reviewed_evaluation(session, call.id):
                if call.status in (CallStatus.ANALYZED.value, CallStatus.EVALUATING.value):
                    call.status = CallStatus.COMPLETED.value
                finish_job(job, JobStatus.SUCCEEDED, "already_reviewed", None)
                await session.commit()
                return None
            profile = (await load_analysis_settings(session)).active()
            if profile is None:
                raise Rejection(
                    ANALYSIS_NOT_CONFIGURED,
                    "No analysis model is selected yet. A platform admin chooses one in AI "
                    "settings; waiting calls are then scored automatically.",
                )
            chosen = await default_template(session, call.organization_id)
            if chosen is None:
                raise Rejection(
                    NOT_CONFIGURED,
                    "Your organization has no default QA scorecard yet. Once an admin sets one, "
                    "waiting calls are scored automatically.",
                )
            template, version = chosen
            template_id, version_id = template.id, version.id
            criteria = criteria_of(version)
            mode, cap = version.critical_fail_mode, version.cap_percent
            segments = await session.scalars(
                select(TranscriptSegment)
                .where(TranscriptSegment.transcript_id == transcript.id)
                .order_by(TranscriptSegment.idx)
            )
            lines = [SegmentLine(s.idx, s.speaker, s.start_ms, s.text, s.end_ms) for s in segments]
            transcript_id = transcript.id
            call.status = CallStatus.EVALUATING.value
            await session.commit()

        try:
            provider = build_llm_provider(profile, environment=ctx.settings.environment)
            outcome = await evaluate_transcript(
                lines,
                criteria,
                critical_fail_mode=mode,
                cap_percent=cap,
                profile=profile,
                provider=provider,
            )
        except LLMConfigError as exc:
            raise Rejection(CONFIG_ERROR, str(exc)) from exc
        except TranscriptTooLongError as exc:
            raise Rejection("transcript_too_long", str(exc)) from exc
        except (EvaluationOutputError, LLMOutputError) as exc:
            raise Rejection(
                "evaluation_invalid_output",
                "The model's scorecard answer couldn't be used, even after asking it to correct "
                "it.",
                {"errors": getattr(exc, "errors", [])[:10]},
            ) from exc
        except LLMPermanentError as exc:
            raise Rejection("evaluation_failed", str(exc)) from exc

        async with tenant_session(ctx.factory, tenant) as session:
            job, call, transcript = await self._load(session, job_id)
            saved_template = await session.get(QATemplate, template_id)
            saved_version = await session.get(QATemplateVersion, version_id)
            stale = (
                call.deleted_at is not None
                or transcript is None
                or transcript.id != transcript_id
                or saved_template is None
                or saved_version is None
            )
            if stale or await reviewed_evaluation(session, call.id):
                # Deleted, re-transcribed, or reviewed by a person meanwhile: keep what's there.
                if call.status == CallStatus.EVALUATING.value:
                    call.status = CallStatus.ANALYZED.value if stale else CallStatus.COMPLETED.value
                finish_job(job, JobStatus.SUCCEEDED, "stale", None)
                await session.commit()
                return None
            assert transcript is not None
            assert saved_template is not None
            assert saved_version is not None
            evaluation = await store_evaluation(
                session,
                call=call,
                transcript=transcript,
                template=saved_template,
                version=saved_version,
                outcome=outcome,
                profile_name=profile.name,
                provider_name=provider.name,
            )
            call.status = CallStatus.COMPLETED.value
            call.failure_code = call.failure_message = None
            call.failure_details = None
            finish_job(job, JobStatus.SUCCEEDED, None, None)
            system_audit(
                session,
                call,
                "call.evaluated",
                {
                    "evaluation_id": str(evaluation.id),
                    "template_version": saved_version.version,
                    "model": outcome.model,
                    "test_data": outcome.is_test,
                    "repaired": outcome.repaired,
                    "needs_review": outcome.needs_review,
                    "evidence_dropped": outcome.evidence_dropped,
                },
            )
            await session.commit()
        return None

    async def reject(
        self, ctx: JobContext, tenant: TenantContext, job_id: uuid.UUID, rejection: Rejection
    ) -> None:
        async with tenant_session(ctx.factory, tenant) as session:
            job, call, _ = await self._load(session, job_id)
            # The analysis is still good: never mark the call itself failed.
            if call.status == CallStatus.EVALUATING.value:
                call.status = CallStatus.ANALYZED.value
            if rejection.code not in WAIT_CODES:
                call.failure_code = rejection.code
                call.failure_message = rejection.message[:500]
            finish_job(job, JobStatus.FAILED, rejection.code, rejection.message)
            system_audit(session, call, "call.evaluation_failed", {"code": rejection.code})
            await session.commit()

    async def give_up(
        self, ctx: JobContext, tenant: TenantContext, job_id: uuid.UUID, error: str
    ) -> None:
        await self.reject(
            ctx,
            tenant,
            job_id,
            Rejection(
                "evaluation_failed",
                "We couldn't score this call after several attempts. Try Evaluate again.",
            ),
        )


async def queue_waiting_evaluations(
    session: AsyncSession, settings: Settings, *, limit: int = 100
) -> list[JobRef]:
    """Analysed calls with no evaluation job yet, or held back only by a configuration problem
    (no default scorecard, no model): queue them (platform context). Calls whose evaluation
    failed for a real reason are left for a person; each is retried at most every 30 minutes."""
    if (await load_analysis_settings(session)).active() is None:
        return []
    recent = datetime.now(UTC) - _RETRY_WAITING_AFTER
    blocked = (
        select(ProcessingJob.call_id)
        .where(
            ProcessingJob.kind == JobKind.EVALUATE_CALL.value,
            ProcessingJob.status.in_((JobStatus.PENDING.value, JobStatus.RUNNING.value))
            | (ProcessingJob.created_at > recent)
            | (
                (ProcessingJob.status == JobStatus.FAILED.value)
                & ProcessingJob.error_code.not_in(WAIT_CODES)
            ),
        )
        .scalar_subquery()
    )
    with_default = (
        select(QATemplate.organization_id).where(QATemplate.is_default.is_(True)).scalar_subquery()
    )
    calls = await session.scalars(
        select(Call)
        .where(
            Call.status == CallStatus.ANALYZED.value,
            Call.deleted_at.is_(None),
            Call.organization_id.in_(with_default),
            Call.id.not_in(blocked),
        )
        .order_by(Call.created_at)
        .limit(limit)
    )
    refs = []
    for call in calls:
        ref = await create_evaluation_job(session, call, settings)
        if ref:
            refs.append(ref)
    return refs
