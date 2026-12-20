"""Calls and recording uploads (Module 5): the API side.

Upload flow (REC-01, REC-02, REC-03, REC-08):

1. ``create_upload`` checks the agent, format, plan allowances and the consent attestation,
   creates the call (``uploading``) and recording (``pending``), and returns signed upload URLs
   for a **staging** key. The browser sends the file straight to storage.
2. ``complete_upload`` finishes a multipart upload, checks the stored size against the declared
   size and the file's first bytes against its format, and queues validation (``uploaded``).
3. The worker (``app.services.processing``) copies the file to its final key, runs ffprobe,
   hashes it, and moves the call to ``queued`` or ``failed``.

Visibility follows the data scope: admins see the organization, supervisors the calls of the
agents in the teams they supervise (and calls recorded for those teams), agents their own.
A call outside your scope is a 404, exactly like one that does not exist.
"""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import ColumnElement, Select, func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.config import Settings
from app.core.errors import (
    AppError,
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnprocessableError,
)
from app.core.media import (
    AUDIO_FORMATS,
    GENERIC_CONTENT_TYPES,
    SNIFF_BYTES,
    audio_format_for,
    sniff_audio_family,
)
from app.core.permissions import P, SystemRole
from app.core.principal import DataScope, Principal
from app.integrations.storage.base import ObjectStorage
from app.models import (
    AIInsight,
    Call,
    Evaluation,
    Organization,
    ProcessingJob,
    Recording,
    Team,
    Transcript,
    TranscriptSegment,
    User,
)
from app.models.call import CONSENT_STATEMENT, CONSENT_STATEMENT_VERSION
from app.models.enums import CallStatus, JobKind, JobStatus, RecordingStatus, UserStatus
from app.repositories.auth import RoleRepository
from app.repositories.base import Paginated, escape_like
from app.repositories.team import MembershipRepository
from app.schemas.call import (
    CallDetail,
    CallListParams,
    CallSummary,
    InsightBrief,
    InsightResponse,
    PersonRef,
    PlaybackResponse,
    ProcessingInfo,
    RecordingInfo,
    TranscriptResponse,
    TranscriptSegmentResponse,
    UploadCreateRequest,
    UploadOptionsResponse,
    UploadPart,
    UploadTicket,
)
from app.schemas.common import PageParams
from app.schemas.organization import OrganizationSettings
from app.schemas.team import TeamSummary
from app.services.analysis.job import create_analysis_job
from app.services.audit import AuditService, RequestMeta
from app.services.plan_usage import (
    MB,
    allowance,
    minutes_used_this_month,
    storage_used_bytes,
)
from app.services.qa.job import create_evaluation_job, reviewed_evaluation
from app.services.transcription import create_transcription_job
from app.utils.ids import uuid7
from app.workers.dispatch import JobRef

MAX_PENDING_UPLOADS_PER_USER = 20
# Calls whose transcription can be (re)started: waiting, transcribed, or failed in transcription.
_REPROCESSABLE = (CallStatus.QUEUED.value, CallStatus.TRANSCRIBED.value, CallStatus.FAILED.value)
_REANALYZABLE = (
    CallStatus.TRANSCRIBED.value,
    CallStatus.ANALYZED.value,
    CallStatus.COMPLETED.value,
)
_REEVALUATABLE = (CallStatus.ANALYZED.value, CallStatus.COMPLETED.value)
_REVIEWED_MESSAGE = (
    "A reviewer has already corrected or finalized this call's QA evaluation; it is kept as it is."
)


class _UploadRejectedError(AppError):
    """An upload that failed a check at completion. The call is marked failed and saved."""

    status_code, code = 422, "upload_rejected"


@dataclass(frozen=True, slots=True)
class CallRow:
    call: Call
    agent_name: str
    team_name: str | None


def _require_org(principal: Principal) -> uuid.UUID:
    if principal.organization_id is None:
        raise PermissionDeniedError("This is only available inside an organization.")
    return principal.organization_id


def scope_filter(principal: Principal) -> ColumnElement[bool] | None:
    """Which calls the principal may see; ``None`` means the whole organization."""
    users = principal.visible_user_ids()
    if users is None:
        return None
    condition: ColumnElement[bool] = Call.agent_id.in_(users)
    teams = principal.visible_team_ids()
    if teams:
        condition = or_(condition, Call.team_id.in_(teams))
    return condition


def staging_key(org_id: uuid.UUID, recording_id: uuid.UUID, ext: str) -> str:
    return f"org/{org_id}/uploads/{recording_id}.{ext}"


def final_key(org_id: uuid.UUID, recording_id: uuid.UUID, ext: str, at: datetime) -> str:
    return f"org/{org_id}/recordings/{at:%Y}/{at:%m}/{recording_id}.{ext}"


class CallService:
    def __init__(
        self,
        session: AsyncSession,
        meta: RequestMeta,
        principal: Principal,
        storage: ObjectStorage,
        settings: Settings,
    ) -> None:
        self.session = session
        self.principal = principal
        self.org_id = _require_org(principal)
        self.storage = storage
        self.settings = settings
        self.audit = AuditService(session, meta)

    # --- helpers ------------------------------------------------------------------------
    def _audit(self, action: str, call_id: uuid.UUID, details: dict[str, object]) -> None:
        self.audit.record(
            action,
            organization_id=self.org_id,
            actor_user_id=self.principal.user_id,
            resource_type="call",
            resource_id=call_id,
            details=details,
        )

    def _require(self, permission: P) -> None:
        if not self.principal.has(permission):
            raise PermissionDeniedError()

    async def _org_settings(self) -> OrganizationSettings:
        raw = await self.session.scalar(
            select(Organization.settings).where(Organization.id == self.org_id)
        )
        return OrganizationSettings.model_validate(raw or {})

    def _scoped(self) -> Select[Call]:
        stmt = select(Call).where(Call.organization_id == self.org_id, Call.deleted_at.is_(None))
        visible = scope_filter(self.principal)
        return stmt.where(visible) if visible is not None else stmt

    async def _get_call(self, call_id: uuid.UUID, *, for_update: bool = False) -> Call:
        stmt = self._scoped().where(Call.id == call_id)
        if for_update:
            stmt = stmt.with_for_update()
        call = await self.session.scalar(stmt)
        if call is None:
            raise NotFoundError("Call not found.")
        return call

    async def _recording(self, call_id: uuid.UUID, *, for_update: bool = False) -> Recording:
        stmt = select(Recording).where(
            Recording.organization_id == self.org_id, Recording.call_id == call_id
        )
        if for_update:
            stmt = stmt.with_for_update()
        recording = await self.session.scalar(stmt)
        if recording is None:
            raise NotFoundError("Recording not found.")
        return recording

    # --- upload -------------------------------------------------------------------------
    async def upload_options(self) -> UploadOptionsResponse:
        self._require(P.CALLS_UPLOAD)
        settings = await self._org_settings()
        limits = await allowance(self.session, self.org_id)
        storage_left = None
        if limits.storage_bytes is not None:
            # Serialize upload starts per organization until this transaction commits (the new
            # recording's declared size is inserted in it), so two uploads at once can't both
            # fit into the last free space.
            await self.session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                {"key": f"upload-storage:{self.org_id}"},
            )
            used = await storage_used_bytes(self.session, self.org_id)
            storage_left = max(limits.storage_bytes - used, 0)
        minutes_left = None
        if limits.monthly_minutes is not None:
            used_minutes = await minutes_used_this_month(self.session, self.org_id)
            minutes_left = max(math.floor(limits.monthly_minutes - used_minutes), 0)
        return UploadOptionsResponse(
            extensions=sorted(AUDIO_FORMATS),
            max_file_bytes=limits.max_file_bytes,
            storage_remaining_bytes=storage_left,
            minutes_remaining=minutes_left,
            max_duration_minutes=self.settings.max_call_duration_minutes,
            allowed_languages=settings.allowed_languages,
            consent_statement=CONSENT_STATEMENT,
            consent_statement_version=CONSENT_STATEMENT_VERSION,
            agents_can_upload=settings.agents_can_upload,
        )

    async def _check_agent(self, agent_id: uuid.UUID) -> User:
        invalid = UnprocessableError(
            "Choose an agent from your organization.", code="invalid_agent"
        )
        visible = self.principal.visible_user_ids()
        if visible is not None and agent_id not in visible:
            raise invalid
        agent = await self.session.scalar(
            select(User).where(
                User.organization_id == self.org_id,
                User.id == agent_id,
                User.deleted_at.is_(None),
                User.status != UserStatus.INVITED.value,
            )
        )
        if agent is None:
            raise invalid
        roles = (await RoleRepository(self.session).role_codes_for_users([agent.id]))[agent.id]
        if SystemRole.AGENT.value not in roles:
            raise UnprocessableError(
                "Calls can only be recorded for employees with the agent role.",
                code="not_an_agent",
            )
        return agent

    async def _check_allowance(self, size: int) -> None:
        limits = await allowance(self.session, self.org_id)
        if not limits.has_plan:
            raise ConflictError(
                "The organization has no active subscription.", code="no_subscription"
            )
        if limits.max_file_bytes is not None and size > limits.max_file_bytes:
            raise UnprocessableError(
                f"Files can be at most {limits.max_file_bytes // MB} MB on your plan.",
                code="file_too_large",
                details={"max_file_bytes": limits.max_file_bytes},
            )
        if limits.storage_bytes is not None:
            # Serialize upload starts per organization until this transaction commits (the new
            # recording's declared size is inserted in it), so two uploads at once can't both
            # fit into the last free space.
            await self.session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                {"key": f"upload-storage:{self.org_id}"},
            )
            used = await storage_used_bytes(self.session, self.org_id)
            if used + size > limits.storage_bytes:
                raise ConflictError(
                    "Your plan's storage is full. Delete old calls or upgrade your plan.",
                    code="storage_limit_reached",
                    details={"storage_bytes": limits.storage_bytes, "used_bytes": used},
                )
        if limits.monthly_minutes is not None:
            used_minutes = await minutes_used_this_month(self.session, self.org_id)
            if used_minutes >= limits.monthly_minutes:
                raise ConflictError(
                    "You've used all of this month's call minutes on your plan.",
                    code="monthly_minutes_exhausted",
                    details={"monthly_minutes": limits.monthly_minutes},
                )

    async def create_upload(self, req: UploadCreateRequest) -> UploadTicket:
        self._require(P.CALLS_UPLOAD)
        found = audio_format_for(req.file_name)
        if found is None:
            raise UnprocessableError(
                "This file type isn't supported.",
                code="unsupported_format",
                details={"extensions": sorted(AUDIO_FORMATS)},
            )
        ext, fmt = found
        declared_type = req.content_type.split(";", 1)[0].strip().lower()
        if declared_type not in GENERIC_CONTENT_TYPES and declared_type not in fmt.content_types:
            raise UnprocessableError(
                f"The file's type ({declared_type}) doesn't match its .{ext} extension.",
                code="content_type_mismatch",
            )
        if req.consent_statement_version != CONSENT_STATEMENT_VERSION:
            raise UnprocessableError(
                "The consent statement has changed. Reload the page and confirm it again.",
                code="consent_outdated",
            )
        org_settings = await self._org_settings()
        if req.language is not None and req.language not in org_settings.allowed_languages:
            raise UnprocessableError(
                "This language isn't enabled for your organization.", code="language_not_allowed"
            )
        agent = await self._check_agent(req.agent_id)
        await self._check_allowance(req.size_bytes)
        pending = await self.session.scalar(
            select(func.count())
            .select_from(Call)
            .where(
                Call.organization_id == self.org_id,
                Call.uploaded_by_id == self.principal.user_id,
                Call.status == CallStatus.UPLOADING.value,
                Call.deleted_at.is_(None),
            )
        )
        if int(pending or 0) >= MAX_PENDING_UPLOADS_PER_USER:
            raise ConflictError(
                "Finish or cancel your other uploads first.", code="too_many_pending_uploads"
            )

        team = (await MembershipRepository(self.session).primary_teams([agent.id])).get(agent.id)
        now = datetime.now(UTC)
        content_type = fmt.canonical_content_type
        call = Call(
            organization_id=self.org_id,
            agent_id=agent.id,
            team_id=team.id if team else None,
            branch_id=agent.branch_id,
            uploaded_by_id=self.principal.user_id,
            external_id=req.external_id,
            customer_ref=req.customer_ref,
            direction=req.direction,
            started_at=req.started_at,
            language=req.language,
            tags=req.tags,
            status=CallStatus.UPLOADING.value,
            consent_confirmed=True,
            consent_confirmed_by_id=self.principal.user_id,
            consent_confirmed_at=now,
            consent_statement_version=CONSENT_STATEMENT_VERSION,
        )
        self.session.add(call)
        try:
            await self.session.flush()
        except IntegrityError as exc:
            await self.session.rollback()
            if "uq_calls_org_external_id" in str(exc.orig):
                raise ConflictError(
                    "A call with this external ID already exists.", code="external_id_taken"
                ) from exc
            raise

        recording_id = uuid7()
        expires = now + timedelta(seconds=self.settings.upload_url_ttl_seconds)
        recording = Recording(
            id=recording_id,
            organization_id=self.org_id,
            call_id=call.id,
            storage_key=final_key(self.org_id, recording_id, ext, now),
            upload_key=staging_key(self.org_id, recording_id, ext),
            status=RecordingStatus.PENDING.value,
            original_filename=req.file_name,
            file_extension=ext,
            content_type=content_type,
            declared_size_bytes=req.size_bytes,
            upload_expires_at=expires,
        )
        ttl = self.settings.upload_url_ttl_seconds
        ticket = UploadTicket(
            call_id=call.id,
            recording_id=recording_id,
            method="single",
            content_type=content_type,
            expires_at=expires,
        )
        if req.size_bytes > self.settings.upload_multipart_threshold_mb * MB:
            part_size = self.settings.upload_part_size_mb * MB
            count = math.ceil(req.size_bytes / part_size)
            upload_id = await self.storage.create_multipart(recording.upload_key, content_type)
            recording.multipart_upload_id = upload_id
            recording.part_count = count
            ticket.method = "multipart"
            ticket.part_size_bytes = part_size
            ticket.parts = [
                UploadPart(
                    part_number=n,
                    url=await self.storage.presign_part(recording.upload_key, upload_id, n, ttl),
                    size_bytes=min(part_size, req.size_bytes - (n - 1) * part_size),
                )
                for n in range(1, count + 1)
            ]
        else:
            ticket.url = await self.storage.presign_put(recording.upload_key, content_type, ttl)
        self.session.add(recording)
        self._audit(
            "call.upload_started",
            call.id,
            {
                "agent_id": str(agent.id),
                "size_bytes": req.size_bytes,
                "format": ext,
                "method": ticket.method,
                "consent_statement_version": CONSENT_STATEMENT_VERSION,
            },
        )
        try:
            await self.session.commit()
        except Exception:
            if recording.multipart_upload_id:
                await self.storage.abort_multipart(
                    recording.upload_key, recording.multipart_upload_id
                )
            raise
        return ticket

    async def _reject_upload(
        self, call: Call, recording: Recording, code: str, message: str
    ) -> None:
        await self.storage.delete(recording.upload_key)
        now = datetime.now(UTC)
        recording.status = RecordingStatus.REJECTED.value
        recording.purged_at = now
        recording.purge_reason = "rejected"
        call.status = CallStatus.FAILED.value
        call.failure_code = code
        call.failure_message = message
        self._audit("call.rejected", call.id, {"code": code})
        await self.session.commit()
        raise _UploadRejectedError(message, code=code)

    async def complete_upload(self, call_id: uuid.UUID) -> tuple[CallDetail, JobRef | None]:
        call = await self._get_call(call_id, for_update=True)
        if call.uploaded_by_id != self.principal.user_id:
            raise PermissionDeniedError("Only the person who started this upload can finish it.")
        recording = await self._recording(call.id, for_update=True)
        if call.status != CallStatus.UPLOADING.value:
            return await self.get(call.id), None  # already completed: idempotent
        key = recording.upload_key
        if recording.multipart_upload_id:
            parts = await self.storage.list_parts(key, recording.multipart_upload_id)
            expected = recording.part_count or 0
            numbers = sorted(p.part_number for p in parts)
            if numbers != list(range(1, expected + 1)):
                raise ConflictError(
                    "Some parts of the file haven't arrived yet.",
                    code="upload_incomplete",
                    details={"received": len(numbers), "expected": expected},
                )
            await self.storage.complete_multipart(
                key, recording.multipart_upload_id, sorted(parts, key=lambda p: p.part_number)
            )
            recording.multipart_upload_id = None
        info = await self.storage.head(key)
        if info is None:
            raise ConflictError("We haven't received the file yet.", code="upload_incomplete")
        if info.size != recording.declared_size_bytes:
            await self._reject_upload(
                call,
                recording,
                "size_mismatch",
                "The uploaded file's size doesn't match the selected file. Please try again.",
            )
        family = sniff_audio_family(await self.storage.read_range(key, 0, SNIFF_BYTES))
        if family != AUDIO_FORMATS[recording.file_extension].family:
            await self._reject_upload(
                call,
                recording,
                "not_audio",
                f"This isn't a valid .{recording.file_extension} audio file.",
            )

        now = datetime.now(UTC)
        recording.status = RecordingStatus.UPLOADED.value
        recording.uploaded_at = now
        recording.size_bytes = info.size
        call.status = CallStatus.UPLOADED.value
        job = ProcessingJob(
            organization_id=self.org_id,
            call_id=call.id,
            kind=JobKind.VALIDATE_RECORDING.value,
            status=JobStatus.PENDING.value,
            idempotency_key=f"{JobKind.VALIDATE_RECORDING.value}:{recording.id}",
            max_attempts=self.settings.job_max_attempts,
            enqueued_at=now,
        )
        self.session.add(job)
        self._audit("call.uploaded", call.id, {"size_bytes": info.size})
        await self.session.commit()
        ref = JobRef(job.id, self.org_id, job.kind)
        return await self.get(call.id), ref

    async def cancel_upload(self, call_id: uuid.UUID) -> None:
        call = await self._get_call(call_id, for_update=True)
        if call.uploaded_by_id != self.principal.user_id:
            raise PermissionDeniedError("Only the person who started this upload can cancel it.")
        if call.status != CallStatus.UPLOADING.value:
            raise ConflictError("This upload has already finished.", code="not_uploading")
        recording = await self._recording(call.id, for_update=True)
        if recording.multipart_upload_id:
            await self.storage.abort_multipart(recording.upload_key, recording.multipart_upload_id)
        await self.storage.delete(recording.upload_key)
        now = datetime.now(UTC)
        recording.status = RecordingStatus.REJECTED.value
        recording.multipart_upload_id = None
        recording.purged_at = now
        recording.purge_reason = "cancelled"
        call.status = CallStatus.FAILED.value
        call.failure_code = "upload_cancelled"
        call.failure_message = "The upload was cancelled."
        call.deleted_at = now
        call.deleted_by_id = self.principal.user_id
        self._audit("call.upload_cancelled", call.id, {})
        await self.session.commit()

    # --- reading ------------------------------------------------------------------------
    def _summary_select(self) -> Select[Call, str, str | None, AIInsight | None]:
        agent = aliased(User)
        stmt = (
            select(Call, agent.full_name, Team.name, AIInsight)
            .join(agent, agent.id == Call.agent_id)
            .outerjoin(Team, Team.id == Call.team_id)
            .outerjoin(AIInsight, AIInsight.call_id == Call.id)
            .where(Call.organization_id == self.org_id, Call.deleted_at.is_(None))
        )
        visible = scope_filter(self.principal)
        if visible is not None:
            stmt = stmt.where(visible)
        return stmt

    @staticmethod
    def _summary(
        call: Call, agent_name: str, team_name: str | None, insight: AIInsight | None = None
    ) -> CallSummary:
        brief = None
        if insight is not None:
            summary = insight.result.get("summary")
            brief = InsightBrief(
                summary_short=summary.get("short") if isinstance(summary, dict) else None,
                customer_sentiment=insight.customer_sentiment,
                intent=insight.intent,
                is_test_data=insight.is_test_data,
            )
        return CallSummary(
            id=call.id,
            status=call.status,
            direction=call.direction,
            started_at=call.started_at,
            duration_seconds=call.duration_seconds,
            language=call.language,
            tags=list(call.tags),
            customer_ref=call.customer_ref,
            external_id=call.external_id,
            agent=PersonRef(id=call.agent_id, full_name=agent_name),
            team=TeamSummary(id=call.team_id, name=team_name)
            if call.team_id and team_name
            else None,
            failure_code=call.failure_code,
            failure_message=call.failure_message,
            created_at=call.created_at,
            insight=brief,
        )

    async def list(self, filters: CallListParams, page: PageParams) -> Paginated[CallSummary]:
        self._require(P.CALLS_READ)
        stmt = self._summary_select()
        if filters.status:
            stmt = stmt.where(Call.status == filters.status)
        if filters.direction:
            stmt = stmt.where(Call.direction == filters.direction)
        if filters.agent_id:
            stmt = stmt.where(Call.agent_id == filters.agent_id)
        if filters.team_id:
            stmt = stmt.where(Call.team_id == filters.team_id)
        when = func.coalesce(Call.started_at, Call.created_at)
        if filters.date_from:
            stmt = stmt.where(when >= filters.date_from)
        if filters.date_to:
            stmt = stmt.where(when < filters.date_to)
        if filters.q:
            pattern = f"%{escape_like(filters.q)}%"
            matching_agents = select(User.id).where(
                User.organization_id == self.org_id,
                User.full_name.ilike(pattern, escape="\\"),
            )
            stmt = stmt.where(
                or_(
                    Call.customer_ref.ilike(pattern, escape="\\"),
                    Call.external_id.ilike(pattern, escape="\\"),
                    Call.agent_id.in_(matching_agents),
                )
            )
        total = await self.session.scalar(select(func.count()).select_from(stmt.subquery()))
        rows = await self.session.execute(
            stmt.order_by(Call.created_at.desc(), Call.id.desc())
            .offset(page.offset)
            .limit(page.page_size)
        )
        items = [self._summary(*row) for row in rows.all()]
        return Paginated(items, int(total or 0), page.page, page.page_size)

    async def get(self, call_id: uuid.UUID) -> CallDetail:
        self._require(P.CALLS_READ)
        row = (await self.session.execute(self._summary_select().where(Call.id == call_id))).first()
        if row is None:
            raise NotFoundError("Call not found.")
        call, agent_name, team_name, insight = row
        names = dict(
            (
                await self.session.execute(
                    select(User.id, User.full_name).where(
                        User.id.in_({call.uploaded_by_id, call.consent_confirmed_by_id})
                    )
                )
            ).all()
        )
        recording = await self.session.scalar(select(Recording).where(Recording.call_id == call.id))
        jobs = await self.session.scalars(
            select(ProcessingJob)
            .where(ProcessingJob.call_id == call.id)
            .order_by(ProcessingJob.created_at)
        )
        summary = self._summary(call, agent_name, team_name, insight)
        playable = recording is not None and recording.status == RecordingStatus.VERIFIED.value
        has_transcript = (
            await self.session.scalar(select(Transcript.id).where(Transcript.call_id == call.id))
        ) is not None
        has_evaluation = (
            await self.session.scalar(
                select(func.count()).select_from(Evaluation).where(Evaluation.call_id == call.id)
            )
        ) or 0
        reviewed = await reviewed_evaluation(self.session, call.id)
        return CallDetail(
            **summary.model_dump(),
            branch_id=call.branch_id,
            uploaded_by=PersonRef(
                id=call.uploaded_by_id, full_name=names.get(call.uploaded_by_id, "")
            ),
            failure_details=call.failure_details,
            consent_confirmed_by=PersonRef(
                id=call.consent_confirmed_by_id,
                full_name=names.get(call.consent_confirmed_by_id, ""),
            ),
            consent_confirmed_at=call.consent_confirmed_at,
            consent_statement_version=call.consent_statement_version,
            recording=RecordingInfo.model_validate(recording) if recording else None,
            processing=[ProcessingInfo.model_validate(j) for j in jobs],
            can_play=playable and self.principal.has(P.RECORDINGS_PLAY),
            has_transcript=has_transcript,
            has_insights=insight is not None,
            can_reanalyze=has_transcript
            and not reviewed
            and self.principal.has(P.CALLS_UPLOAD)
            and call.status in _REANALYZABLE,
            can_reprocess=playable
            and not reviewed
            and self.principal.has(P.CALLS_UPLOAD)
            and call.status in _REPROCESSABLE,
            has_evaluation=bool(has_evaluation),
            can_reevaluate=insight is not None
            and not reviewed
            and self.principal.has(P.EVALUATIONS_REVIEW)
            and call.status in _REEVALUATABLE,
        )

    async def playback(self, call_id: uuid.UUID) -> PlaybackResponse:
        """REC-06: a signed URL of at most 5 minutes, after the scope check; always audited."""
        self._require(P.RECORDINGS_PLAY)
        call = await self._get_call(call_id)
        recording = await self._recording(call.id)
        if recording.status != RecordingStatus.VERIFIED.value:
            reason = (
                "The audio was deleted under your organization's retention policy."
                if recording.purge_reason == "retention"
                else "The audio for this call isn't available."
            )
            raise ConflictError(reason, code="recording_unavailable")
        ttl = self.settings.playback_url_ttl_seconds
        url = await self.storage.presign_get(
            recording.storage_key,
            ttl,
            filename=recording.original_filename,
            content_type=recording.content_type,
        )
        self.audit.record(
            "recording.accessed",
            organization_id=self.org_id,
            actor_user_id=self.principal.user_id,
            resource_type="recording",
            resource_id=recording.id,
            details={"call_id": str(call.id), "ttl_seconds": ttl},
        )
        await self.session.commit()
        return PlaybackResponse(
            url=url,
            expires_at=datetime.now(UTC) + timedelta(seconds=ttl),
            content_type=recording.content_type,
        )

    async def delete(self, call_id: uuid.UUID) -> None:
        self._require(P.CALLS_DELETE)
        call = await self._get_call(call_id, for_update=True)
        recording = await self.session.scalar(
            select(Recording).where(Recording.call_id == call.id).with_for_update()
        )
        now = datetime.now(UTC)
        if recording is not None:
            if recording.multipart_upload_id:
                await self.storage.abort_multipart(
                    recording.upload_key, recording.multipart_upload_id
                )
                recording.multipart_upload_id = None
            # Delete the audio first: if storage is down the call stays as it was (503).
            await self.storage.delete(recording.storage_key)
            await self.storage.delete(recording.upload_key)
            if recording.status != RecordingStatus.REJECTED.value:
                recording.status = RecordingStatus.PURGED.value
                recording.purged_at = now
                recording.purge_reason = "deleted"
        jobs = await self.session.scalars(
            select(ProcessingJob).where(
                ProcessingJob.call_id == call.id,
                ProcessingJob.status.in_((JobStatus.PENDING.value, JobStatus.RUNNING.value)),
            )
        )
        for job in jobs:
            job.status = JobStatus.FAILED.value
            job.error_code = "call_deleted"
            job.finished_at = now
        call.deleted_at = now
        call.deleted_by_id = self.principal.user_id
        self._audit("call.deleted", call.id, {"status": call.status})
        await self.session.commit()

    # --- transcripts (Module 6) ----------------------------------------------------------
    async def transcript(self, call_id: uuid.UUID) -> TranscriptResponse:
        self._require(P.CALLS_READ)
        call = await self._get_call(call_id)
        transcript = await self.session.scalar(
            select(Transcript).where(
                Transcript.organization_id == self.org_id, Transcript.call_id == call.id
            )
        )
        if transcript is None:
            raise NotFoundError("This call has no transcript yet.", code="no_transcript")
        segments = await self.session.scalars(
            select(TranscriptSegment)
            .where(TranscriptSegment.transcript_id == transcript.id)
            .order_by(TranscriptSegment.idx)
        )
        return TranscriptResponse.model_validate(
            {
                **{
                    c: getattr(transcript, c)
                    for c in TranscriptResponse.model_fields
                    if c != "segments"
                },
                "segments": [TranscriptSegmentResponse.model_validate(seg) for seg in segments],
            }
        )

    async def reprocess(self, call_id: uuid.UUID) -> tuple[CallDetail, JobRef]:
        """Start transcription again (STT-07): after a failure, or to use a newer model."""
        self._require(P.CALLS_UPLOAD)
        call = await self._get_call(call_id, for_update=True)
        recording = await self._recording(call.id)
        if recording.status != RecordingStatus.VERIFIED.value:
            raise ConflictError(
                "The audio for this call isn't available.", code="recording_unavailable"
            )
        if call.status not in _REPROCESSABLE or (
            call.status == CallStatus.FAILED.value
            and not (call.failure_code or "").startswith(("transcription", "audio_unreadable"))
        ):
            raise ConflictError("This call can't be reprocessed now.", code="not_reprocessable")
        if await reviewed_evaluation(self.session, call.id):
            raise ConflictError(_REVIEWED_MESSAGE, code="evaluation_reviewed")
        busy = await self.session.scalar(
            select(func.count())
            .select_from(ProcessingJob)
            .where(
                ProcessingJob.call_id == call.id,
                ProcessingJob.status.in_((JobStatus.PENDING.value, JobStatus.RUNNING.value)),
            )
        )
        if busy:
            raise ConflictError("This call is already being processed.", code="already_processing")
        ref = await create_transcription_job(self.session, call, self.settings)
        if ref is None:
            raise ConflictError(
                "No transcription model is selected yet. A platform admin chooses one in "
                "AI settings.",
                code="transcription_not_configured",
            )
        call.status = CallStatus.QUEUED.value
        call.failure_code = call.failure_message = None
        call.failure_details = None
        self._audit("call.reprocess_requested", call.id, {})
        await self.session.commit()
        return await self.get(call.id), ref

    # --- AI insights (Module 7) ------------------------------------------------------------
    async def insights(self, call_id: uuid.UUID) -> InsightResponse:
        self._require(P.CALLS_READ)
        call = await self._get_call(call_id)  # scope and tenant checks: 404 outside them
        insight = await self.session.scalar(
            select(AIInsight).where(
                AIInsight.organization_id == self.org_id, AIInsight.call_id == call.id
            )
        )
        if insight is None:
            raise NotFoundError("This call hasn't been analysed yet.", code="no_insights")
        # Usage and cost are commercial details for organization admins only.
        admin = self.principal.scope is DataScope.ORGANIZATION
        cost = insight.cost_usd_micros
        return InsightResponse(
            id=insight.id,
            call_id=insight.call_id,
            transcript_id=insight.transcript_id,
            is_test_data=insight.is_test_data,
            provider=insight.provider,
            model=insight.model,
            profile=insight.profile,
            prompt_version=insight.prompt_version,
            created_at=insight.created_at,
            result=insight.result,
            evidence_checked=insight.evidence_checked,
            evidence_dropped=insight.evidence_dropped,
            input_tokens=insight.input_tokens if admin else None,
            output_tokens=insight.output_tokens if admin else None,
            estimated_cost_usd=(Decimal(cost) / 1_000_000 if admin and cost is not None else None),
        )

    async def reanalyze(self, call_id: uuid.UUID) -> tuple[CallDetail, JobRef]:
        """Run AI analysis again: after a failure, or with a newer model or prompt."""
        self._require(P.CALLS_UPLOAD)
        call = await self._get_call(call_id, for_update=True)
        transcript = await self.session.scalar(
            select(Transcript.id).where(Transcript.call_id == call.id)
        )
        if transcript is None or call.status not in _REANALYZABLE:
            raise ConflictError("Only transcribed calls can be analysed.", code="not_analyzable")
        if await reviewed_evaluation(self.session, call.id):
            raise ConflictError(_REVIEWED_MESSAGE, code="evaluation_reviewed")
        busy = await self.session.scalar(
            select(func.count())
            .select_from(ProcessingJob)
            .where(
                ProcessingJob.call_id == call.id,
                ProcessingJob.status.in_((JobStatus.PENDING.value, JobStatus.RUNNING.value)),
            )
        )
        if busy:
            raise ConflictError("This call is already being processed.", code="already_processing")
        ref = await create_analysis_job(self.session, call, self.settings)
        if ref is None:
            raise ConflictError(
                "No analysis model is selected yet. A platform admin chooses one in AI settings.",
                code="analysis_not_configured",
            )
        call.failure_code = call.failure_message = None
        call.failure_details = None
        self._audit("call.reanalysis_requested", call.id, {})
        await self.session.commit()
        return await self.get(call.id), ref

    async def reevaluate(self, call_id: uuid.UUID) -> tuple[CallDetail, JobRef]:
        """Score the call again against the default scorecard (after a failure, or after the
        scorecard or model changed). Refused once a reviewer has worked on its evaluation."""
        self._require(P.EVALUATIONS_REVIEW)
        call = await self._get_call(call_id, for_update=True)
        analysed = await self.session.scalar(
            select(AIInsight.id).where(AIInsight.call_id == call.id)
        )
        if analysed is None or call.status not in _REEVALUATABLE:
            raise ConflictError("Only analysed calls can be scored.", code="not_evaluable")
        if await reviewed_evaluation(self.session, call.id):
            raise ConflictError(_REVIEWED_MESSAGE, code="evaluation_reviewed")
        busy = await self.session.scalar(
            select(func.count())
            .select_from(ProcessingJob)
            .where(
                ProcessingJob.call_id == call.id,
                ProcessingJob.status.in_((JobStatus.PENDING.value, JobStatus.RUNNING.value)),
            )
        )
        if busy:
            raise ConflictError("This call is already being processed.", code="already_processing")
        ref = await create_evaluation_job(self.session, call, self.settings)
        if ref is None:
            raise ConflictError(
                "Scoring needs a default QA scorecard and a selected analysis model.",
                code="qa_not_configured",
            )
        call.failure_code = call.failure_message = None
        call.failure_details = None
        self._audit("call.reevaluation_requested", call.id, {})
        await self.session.commit()
        return await self.get(call.id), ref
