"""Transcription (Module 6: STT-01 to STT-07).

The job:

1. uses the **active profile** chosen in the platform's AI settings (no profile → the call keeps
   waiting and is picked up automatically once a model is selected);
2. downloads the verified recording and prepares it with ffmpeg: stereo calls are split into
   one channel per speaker, everything is 16 kHz mono MP3 in chunks under the provider's limit;
3. transcribes each chunk, shifts segment times back onto the call, and assigns speaker roles:

   * stereo → by channel, from the organization's ``stereo_agent_channel`` (reliable);
   * a model that separates speakers → the first speaker of each chunk is taken as the agent,
     the others as the customer (an estimate; the UI says so);
   * otherwise → ``unknown``;

4. stores the transcript (replacing an older one) and moves the call to ``transcribed``.

Failures never delete the recording. No model configured, or a rejected key, puts the call back
to waiting; bad audio or a refused request fails the call with the provider's reason (an admin
can reprocess); transient errors retry with backoff.
"""

from __future__ import annotations

import logging
import tempfile
import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.tenancy import TenantContext, tenant_session
from app.integrations.media.audio import CONTENT_TYPE, AudioPrepError, chunk_seconds, prepare_audio
from app.integrations.stt.base import (
    STTConfigError,
    STTPermanentError,
    STTRequest,
    STTSegment,
)
from app.integrations.stt.registry import build_provider
from app.models import Call, Organization, ProcessingJob, Recording, Transcript, TranscriptSegment
from app.models.enums import (
    CallStatus,
    JobKind,
    JobStatus,
    RecordingStatus,
    SpeakerRole,
    SpeakerSource,
)
from app.schemas.ai import TranscriptionProfile
from app.schemas.organization import OrganizationSettings
from app.services.ai_settings import load_transcription_settings
from app.services.analysis.job import create_analysis_job
from app.services.jobs import JobContext, Rejection, finish_job, system_audit
from app.workers.dispatch import JobRef

logger = logging.getLogger(__name__)

NOT_CONFIGURED = "transcription_not_configured"
CONFIG_ERROR = "transcription_config_error"
_WAIT_CODES = (NOT_CONFIGURED, CONFIG_ERROR)  # the call goes back to waiting, not to failed


async def create_transcription_job(
    session: AsyncSession, call: Call, settings: Settings
) -> JobRef | None:
    """Queue a transcription for ``call`` in the caller's transaction, if a model is selected."""
    active = (await load_transcription_settings(session)).active()
    if active is None:
        return None
    previous = await session.scalar(
        select(func.count())
        .select_from(ProcessingJob)
        .where(
            ProcessingJob.call_id == call.id,
            ProcessingJob.kind == JobKind.TRANSCRIBE_CALL.value,
        )
    )
    job = ProcessingJob(
        organization_id=call.organization_id,
        call_id=call.id,
        kind=JobKind.TRANSCRIBE_CALL.value,
        status=JobStatus.PENDING.value,
        idempotency_key=f"{JobKind.TRANSCRIBE_CALL.value}:{call.id}:{int(previous or 0) + 1}",
        max_attempts=settings.job_max_attempts,
        enqueued_at=datetime.now(UTC),
    )
    session.add(job)
    await session.flush()
    return JobRef(job.id, call.organization_id, job.kind)


def assign_roles(
    segments: list[tuple[Decimal, STTSegment, int | None]],
    *,
    split_channels: bool,
    agent_channel: int,
    provider_speakers: bool,
) -> tuple[list[str], SpeakerSource]:
    """Speaker role per segment, and how the roles were decided (STT-05, STT-06).

    ``segments`` holds (chunk offset, segment, channel) in call order.
    """
    if split_channels:
        roles = [
            SpeakerRole.AGENT.value if channel == agent_channel else SpeakerRole.CUSTOMER.value
            for _, _, channel in segments
        ]
        return roles, SpeakerSource.CHANNEL
    if provider_speakers and any(s.speaker for _, s, _ in segments):
        # Labels are per chunk ("A" in one chunk needn't be "A" in the next), so the first
        # speaker of each chunk is taken as the agent: agents usually open the call and each
        # part. An estimate, and labelled as one.
        first_in_chunk: dict[Decimal, str] = {}
        roles = []
        for offset, segment, _ in segments:
            label = segment.speaker or "?"
            first = first_in_chunk.setdefault(offset, label)
            roles.append(SpeakerRole.AGENT.value if label == first else SpeakerRole.CUSTOMER.value)
        return roles, SpeakerSource.PROVIDER
    return [SpeakerRole.UNKNOWN.value] * len(segments), SpeakerSource.NONE


def _ms(seconds: Decimal) -> int:
    return int((seconds * 1000).to_integral_value())


class TranscribeCall:
    async def _load(
        self, session: AsyncSession, job_id: uuid.UUID, *, lock: bool = False
    ) -> tuple[ProcessingJob, Call, Recording | None]:
        stmt = select(ProcessingJob).where(ProcessingJob.id == job_id)
        job = (await session.scalars(stmt.with_for_update() if lock else stmt)).one()
        call_stmt = select(Call).where(Call.id == job.call_id)
        call = (await session.scalars(call_stmt.with_for_update() if lock else call_stmt)).one()
        recording = await session.scalar(select(Recording).where(Recording.call_id == call.id))
        return job, call, recording

    async def run(
        self, ctx: JobContext, tenant: TenantContext, job_id: uuid.UUID
    ) -> list[JobRef] | None:
        async with tenant_session(ctx.factory, tenant) as session:
            job, call, rec = await self._load(session, job_id, lock=True)
            if (
                call.deleted_at is not None
                or rec is None
                or rec.status != RecordingStatus.VERIFIED.value
            ):
                finish_job(job, JobStatus.SUCCEEDED, "nothing_to_do", None)
                await session.commit()
                return None
            profile = (await load_transcription_settings(session)).active()
            if profile is None:
                raise Rejection(
                    NOT_CONFIGURED,
                    "No transcription model is selected yet. A platform admin chooses one in "
                    "AI settings; waiting calls are then transcribed automatically.",
                )
            raw_settings = await session.scalar(
                select(Organization.settings).where(Organization.id == call.organization_id)
            )
            org_settings = OrganizationSettings.model_validate(raw_settings or {})
            call.status = CallStatus.TRANSCRIBING.value
            key, channels, language_hint = rec.storage_key, rec.channels, call.language
            await session.commit()

        try:
            provider = build_provider(profile, environment=ctx.settings.environment)
        except STTConfigError as exc:
            raise Rejection(CONFIG_ERROR, str(exc)) from exc
        split = channels == 2
        collected: list[tuple[Decimal, STTSegment, int | None]] = []
        languages: Counter[str] = Counter()
        audio_seconds = Decimal(0)
        with tempfile.TemporaryDirectory(prefix="callmind-stt-") as tmp:
            workdir = Path(tmp)
            source = workdir / "source"
            await ctx.storage.download(key, source)
            try:
                chunks = await prepare_audio(
                    source,
                    workdir,
                    split_channels=split,
                    max_chunk_seconds=chunk_seconds(profile.max_upload_mb, profile.chunk_minutes),
                    ffmpeg_path=ctx.settings.ffmpeg_path,
                    timeout_seconds=ctx.settings.ffprobe_timeout_seconds * 5,
                )
            except AudioPrepError as exc:
                raise Rejection(
                    "audio_unreadable", "The audio couldn't be prepared for transcription."
                ) from exc
            for chunk in chunks:
                request = STTRequest(chunk.path, CONTENT_TYPE, chunk.duration, language_hint)
                try:
                    result = await provider.transcribe(request)
                except STTConfigError as exc:
                    raise Rejection(CONFIG_ERROR, str(exc)) from exc
                except STTPermanentError as exc:
                    raise Rejection("transcription_failed", str(exc)) from exc
                audio_seconds += chunk.duration
                if result.language:
                    languages[result.language] += 1
                segments = result.segments or (
                    [STTSegment(Decimal(0), chunk.duration, result.text)] if result.text else []
                )
                collected.extend((chunk.offset, s, chunk.channel) for s in segments)

        collected.sort(key=lambda item: (item[0] + item[1].start, item[2] or 0))
        roles, source_kind = assign_roles(
            collected,
            split_channels=split,
            agent_channel=0 if org_settings.stereo_agent_channel == "left" else 1,
            provider_speakers=profile.supports_speakers,
        )
        return await self._save(
            ctx,
            tenant,
            job_id,
            profile,
            provider_name=provider.name,
            model=provider.model,
            is_test=provider.is_test,
            collected=collected,
            roles=roles,
            source=source_kind,
            language=languages.most_common(1)[0][0] if languages else language_hint,
            language_hint=language_hint,
            audio_seconds=audio_seconds,
        )

    async def _save(
        self,
        ctx: JobContext,
        tenant: TenantContext,
        job_id: uuid.UUID,
        profile: TranscriptionProfile,
        *,
        provider_name: str,
        model: str,
        is_test: bool,
        collected: list[tuple[Decimal, STTSegment, int | None]],
        roles: list[str],
        source: SpeakerSource,
        language: str | None,
        language_hint: str | None,
        audio_seconds: Decimal,
    ) -> list[JobRef]:
        async with tenant_session(ctx.factory, tenant) as session:
            job, call, rec = await self._load(session, job_id, lock=True)
            if call.deleted_at is not None or rec is None:
                finish_job(job, JobStatus.SUCCEEDED, "nothing_to_do", None)
                await session.commit()
                return []
            await session.execute(delete(Transcript).where(Transcript.call_id == call.id))
            # Encoders pad the last frame; no segment may run past the recording's real end.
            limit_ms = _ms(rec.duration_seconds) if rec.duration_seconds else None

            def clamp(ms: int) -> int:
                return min(ms, limit_ms) if limit_ms is not None else ms

            texts = [s.text for _, s, _ in collected]
            confidences = [s.confidence for _, s, _ in collected if s.confidence is not None]
            transcript = Transcript(
                organization_id=call.organization_id,
                call_id=call.id,
                provider=provider_name,
                model=model,
                profile=profile.name,
                is_test_data=is_test,
                language=language,
                language_hint=language_hint,
                confidence=(
                    (sum(confidences, Decimal(0)) / len(confidences)).quantize(Decimal("0.0001"))
                    if confidences
                    else None
                ),
                speaker_source=source.value,
                full_text="\n".join(texts),
                word_count=sum(len(t.split()) for t in texts),
                audio_seconds=audio_seconds,
                chunks=len({(offset, channel) for offset, _, channel in collected}) or 1,
            )
            session.add(transcript)
            await session.flush()
            session.add_all(
                TranscriptSegment(
                    organization_id=call.organization_id,
                    transcript_id=transcript.id,
                    idx=i,
                    start_ms=clamp(_ms(offset + segment.start)),
                    end_ms=clamp(max(_ms(offset + segment.end), _ms(offset + segment.start))),
                    speaker=role,
                    raw_speaker=segment.speaker,
                    channel=channel,
                    text=segment.text,
                    confidence=segment.confidence,
                )
                for i, ((offset, segment, channel), role) in enumerate(
                    zip(collected, roles, strict=True)
                )
            )
            call.status = CallStatus.TRANSCRIBED.value
            call.failure_code = call.failure_message = None
            call.failure_details = None
            finish_job(job, JobStatus.SUCCEEDED, None, None)
            system_audit(
                session,
                call,
                "call.transcribed",
                {
                    "profile": profile.name,
                    "provider": provider_name,
                    "model": model,
                    "test_data": is_test,
                    "segments": len(collected),
                    "speaker_source": source.value,
                },
            )
            follow_up = await create_analysis_job(session, call, ctx.settings)
            await session.commit()
        return [follow_up] if follow_up else []

    async def reject(
        self, ctx: JobContext, tenant: TenantContext, job_id: uuid.UUID, rejection: Rejection
    ) -> None:
        async with tenant_session(ctx.factory, tenant) as session:
            job, call, _ = await self._load(session, job_id, lock=True)
            if rejection.code in _WAIT_CODES:
                # Fixable in settings: the call waits and is picked up again automatically.
                if call.status == CallStatus.TRANSCRIBING.value:
                    call.status = CallStatus.QUEUED.value
            elif call.status in (CallStatus.TRANSCRIBING.value, CallStatus.QUEUED.value):
                call.status = CallStatus.FAILED.value
                call.failure_code = rejection.code
                call.failure_message = rejection.message[:500]
            finish_job(job, JobStatus.FAILED, rejection.code, rejection.message)
            system_audit(session, call, "call.transcription_failed", {"code": rejection.code})
            await session.commit()

    async def give_up(
        self, ctx: JobContext, tenant: TenantContext, job_id: uuid.UUID, error: str
    ) -> None:
        await self.reject(
            ctx,
            tenant,
            job_id,
            Rejection(
                "transcription_failed",
                "We couldn't transcribe this call after several attempts. Try Reprocess.",
            ),
        )


async def queue_waiting_calls(
    session: AsyncSession, settings: Settings, *, limit: int = 100
) -> list[JobRef]:
    """Calls waiting for transcription with no live job: queue them (platform context).

    Covers calls validated before a model was selected and calls whose job was put back to
    waiting by a configuration problem. A call is retried at most every 30 minutes.
    """
    if (await load_transcription_settings(session)).active() is None:
        return []
    recent = datetime.now(UTC) - timedelta(minutes=30)
    busy = (
        select(ProcessingJob.call_id)
        .where(
            ProcessingJob.kind == JobKind.TRANSCRIBE_CALL.value,
            (ProcessingJob.status.in_((JobStatus.PENDING.value, JobStatus.RUNNING.value)))
            | (ProcessingJob.created_at > recent),
        )
        .scalar_subquery()
    )
    calls = await session.scalars(
        select(Call)
        .join(Recording, Recording.call_id == Call.id)
        .where(
            Call.status == CallStatus.QUEUED.value,
            Call.deleted_at.is_(None),
            Recording.status == RecordingStatus.VERIFIED.value,
            Call.id.not_in(busy),
        )
        .order_by(Call.created_at)
        .limit(limit)
    )
    refs = []
    for call in calls:
        ref = await create_transcription_job(session, call, settings)
        if ref:
            refs.append(ref)
    return refs
