"""Notifications (Module 12: NOT-01 to NOT-03).

Events and who hears about them (in-app always; email per the organization's preferences):

| Event | Recipients | Raised |
|---|---|---|
| call processed | whoever uploaded the call | when its last processing job finishes |
| call failed | whoever uploaded the call | when a job marks the call failed or records a failure |
| low QA score | the agent's team supervisors and the organization admins | after scoring |
| escalation | the same | after analysis |
| plan usage at 80% / 100% | organization admins (always emailed) | hourly sweep |
| trial ending (3 days) | organization admins (always emailed) | daily sweep |

Results from the development test models never raise low-score or escalation alerts: they
aren't real assessments. Each event notifies a person at most once (``dedupe_key``). Emails go
through an outbox (``email_status = pending``) delivered by a sweep, so a mail problem never
holds up processing.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.core.config import Settings
from app.core.tenancy import TenantContext, tenant_session
from app.integrations.email.sender import EmailMessage
from app.models import (
    AIInsight,
    Call,
    Evaluation,
    Notification,
    Organization,
    ProcessingJob,
    QATemplateVersion,
    Role,
    Subscription,
    TeamMembership,
    User,
    UserRole,
)
from app.models.enums import (
    CallStatus,
    EmailStatus,
    JobKind,
    JobStatus,
    NotificationType,
    SubscriptionStatus,
    UserStatus,
)
from app.schemas.organization import OrganizationSettings
from app.services.jobs import JobContext
from app.services.plan_usage import allowance, minutes_used_this_month, storage_used_bytes

logger = logging.getLogger(__name__)

T = NotificationType
FINISHED = (CallStatus.TRANSCRIBED.value, CallStatus.ANALYZED.value, CallStatus.COMPLETED.value)
TRIAL_WARNING = timedelta(days=3)
MAX_EMAIL_ATTEMPTS = 5


@dataclass(frozen=True, slots=True)
class Event:
    type: NotificationType
    title: str
    body: str
    link: str | None
    key: str
    email: bool


async def notify(
    session: AsyncSession, organization_id: uuid.UUID, users: Iterable[uuid.UUID], event: Event
) -> int:
    """Add one notification per user, skipping anyone already notified of this event."""
    rows = [
        {
            "id": uuid.uuid4(),
            "organization_id": organization_id,
            "user_id": user_id,
            "type": event.type.value,
            "title": event.title[:200],
            "body": event.body[:1000],
            "link": event.link,
            "dedupe_key": event.key[:200],
            "email_status": (EmailStatus.PENDING if event.email else EmailStatus.NONE).value,
            "email_attempts": 0,
        }
        for user_id in dict.fromkeys(users)
    ]
    if not rows:
        return 0
    result = await session.execute(
        insert(Notification)
        .values(rows)
        .on_conflict_do_nothing(index_elements=["user_id", "dedupe_key"])
        .returning(Notification.id)
    )
    return len(result.all())


# --- recipients -----------------------------------------------------------------------------


async def org_admins(session: AsyncSession, organization_id: uuid.UUID) -> list[uuid.UUID]:
    return list(
        await session.scalars(
            select(User.id)
            .join(UserRole, UserRole.user_id == User.id)
            .join(Role, Role.id == UserRole.role_id)
            .where(
                User.organization_id == organization_id,
                User.status == UserStatus.ACTIVE.value,
                User.deleted_at.is_(None),
                Role.code == "org_admin",
            )
        )
    )


async def team_supervisors(session: AsyncSession, call: Call) -> list[uuid.UUID]:
    if call.team_id is None:
        return []
    return list(
        await session.scalars(
            select(User.id)
            .join(TeamMembership, TeamMembership.user_id == User.id)
            .where(
                TeamMembership.team_id == call.team_id,
                TeamMembership.role == "supervisor",
                User.status == UserStatus.ACTIVE.value,
                User.deleted_at.is_(None),
            )
        )
    )


async def _uploader(session: AsyncSession, call: Call) -> list[uuid.UUID]:
    active = await session.scalar(
        select(User.id).where(
            User.id == call.uploaded_by_id,
            User.status == UserStatus.ACTIVE.value,
            User.deleted_at.is_(None),
        )
    )
    return [active] if active else []


async def _settings(session: AsyncSession, organization_id: uuid.UUID) -> OrganizationSettings:
    raw = await session.scalar(
        select(Organization.settings).where(Organization.id == organization_id)
    )
    return OrganizationSettings.model_validate(raw or {})


# --- events from processing jobs --------------------------------------------------------------


async def after_job(ctx: JobContext, tenant: TenantContext, job_id: uuid.UUID) -> None:
    """Called by the job runner once a job has finished (any outcome). Never raises."""
    try:
        async with tenant_session(ctx.factory, tenant) as session:
            await _after_job(session, job_id)
            await session.commit()
    except Exception:  # notifications must never break processing
        logger.exception("notification_failed", extra={"job_id": str(job_id)})


async def _after_job(session: AsyncSession, job_id: uuid.UUID) -> None:
    job = await session.get(ProcessingJob, job_id)
    if job is None:
        return
    call = await session.get(Call, job.call_id)
    if call is None or call.deleted_at is not None:
        return
    agent = await session.scalar(select(User.full_name).where(User.id == call.agent_id)) or ""
    prefs = await _settings(session, call.organization_id)
    link = f"/calls/{call.id}"
    org = call.organization_id

    if job.status == JobStatus.FAILED.value:
        if call.failure_code and call.failure_code == job.error_code:
            await notify(
                session,
                org,
                await _uploader(session, call),
                Event(
                    T.CALL_FAILED,
                    "A call couldn't be processed",
                    f"{agent}'s call: {call.failure_message or 'processing failed.'}",
                    link,
                    f"call_failed:{job.id}",
                    prefs.notifications.processing_failed,
                ),
            )
        return
    if job.status != JobStatus.SUCCEEDED.value or job.error_code is not None:
        return  # retrying, skipped, or nothing to do

    watchers: list[uuid.UUID] | None = None
    if job.kind == JobKind.ANALYZE_CALL.value:
        insight = await session.scalar(select(AIInsight).where(AIInsight.call_id == call.id))
        if insight and insight.escalation_detected and not insight.is_test_data:
            escalation = (insight.result.get("outcome") or {}).get("escalation") or {}
            reason = str(escalation.get("reason") or "").strip()
            watchers = [*await team_supervisors(session, call), *await org_admins(session, org)]
            await notify(
                session,
                org,
                watchers,
                Event(
                    T.ESCALATION,
                    "Escalation on a call",
                    f"{agent}'s call was escalated{': ' + reason if reason else '.'}",
                    link,
                    f"escalation:{insight.id}:{job.id}",
                    prefs.notifications.escalation,
                ),
            )

    score_text = ""
    if job.kind == JobKind.EVALUATE_CALL.value:
        evaluation = await session.scalar(
            select(Evaluation)
            .where(Evaluation.call_id == call.id)
            .order_by(Evaluation.updated_at.desc())
            .limit(1)
        )
        if evaluation is not None and evaluation.final_percent is not None:
            pct = evaluation.final_percent.normalize()
            score_text = f" QA score {pct:f}% (AI-generated, not yet reviewed)."
            threshold = prefs.low_score_threshold
            if not evaluation.is_test_data and evaluation.final_percent < Decimal(threshold):
                name = await session.scalar(
                    select(QATemplateVersion.name).where(
                        QATemplateVersion.id == evaluation.template_version_id
                    )
                )
                if watchers is None:
                    watchers = [
                        *await team_supervisors(session, call),
                        *await org_admins(session, org),
                    ]
                await notify(
                    session,
                    org,
                    watchers,
                    Event(
                        T.LOW_QA_SCORE,
                        f"Low QA score: {pct:f}%",
                        f"{agent}'s call scored {pct:f}% on “{name}” (your threshold is "
                        f"{threshold}%). It is an AI draft until a reviewer finalizes it.",
                        link,
                        f"low_score:{evaluation.id}:{job.id}",
                        prefs.notifications.low_score,
                    ),
                )

    # "Processed": the last job of the call's pipeline is done (nothing queued, nothing finished
    # after it, so replaying an earlier job's event doesn't announce the call again).
    later: ColumnElement[bool] = ProcessingJob.status.in_(
        (JobStatus.PENDING.value, JobStatus.RUNNING.value)
    )
    if job.finished_at is not None:
        later = or_(later, ProcessingJob.finished_at > job.finished_at)
    pending = await session.scalar(
        select(func.count())
        .select_from(ProcessingJob)
        .where(ProcessingJob.call_id == call.id, ProcessingJob.id != job.id, later)
    )
    if call.status in FINISHED and not pending and job.kind != JobKind.VALIDATE_RECORDING.value:
        stage = {
            CallStatus.TRANSCRIBED.value: "transcribed",
            CallStatus.ANALYZED.value: "transcribed and analysed",
            CallStatus.COMPLETED.value: "transcribed, analysed and scored",
        }[call.status]
        await notify(
            session,
            org,
            await _uploader(session, call),
            Event(
                T.CALL_PROCESSED,
                "A call is ready",
                f"{agent}'s call has been {stage}.{score_text}",
                link,
                f"call_processed:{job.id}",
                prefs.notifications.evaluation_ready,
            ),
        )


# --- sweeps -----------------------------------------------------------------------------------


async def check_usage(session: AsyncSession, now: datetime | None = None) -> int:
    """Plan usage at 80% and 100% of this month's minutes or of storage (platform context).
    Each threshold notifies once per month."""
    now = now or datetime.now(UTC)
    created = 0
    orgs = await session.scalars(
        select(Organization.id)
        .join(Subscription, Subscription.organization_id == Organization.id)
        .where(
            Organization.deleted_at.is_(None),
            Subscription.status.in_(
                (
                    SubscriptionStatus.TRIALING.value,
                    SubscriptionStatus.ACTIVE.value,
                    SubscriptionStatus.PAST_DUE.value,
                )
            ),
        )
    )
    for org_id in list(orgs):
        plan = await allowance(session, org_id)
        checks = []
        if plan.monthly_minutes:
            used = await minutes_used_this_month(session, org_id)
            checks.append(("minutes", "this month's call minutes", used / plan.monthly_minutes))
        if plan.storage_bytes:
            used_bytes = await storage_used_bytes(session, org_id)
            checks.append(
                ("storage", "your recording storage", Decimal(used_bytes) / plan.storage_bytes)
            )
        for metric, label, share in checks:
            level = 100 if share >= 1 else 80 if share >= Decimal("0.8") else None
            if level is None:
                continue
            title = (
                f"You've used all of {label}"
                if level == 100
                else f"You've used {int(share * 100)}% of {label}"
            )
            body = (
                "New recordings are refused until the limit resets or the plan is upgraded."
                if level == 100
                else "When the limit is reached, new recordings are refused."
            )
            created += await notify(
                session,
                org_id,
                await org_admins(session, org_id),
                Event(
                    T.USAGE_LIMIT,
                    title,
                    body,
                    "/organization",
                    f"usage:{metric}:{now:%Y-%m}:{level}",
                    True,
                ),
            )
    return created


async def check_trials(session: AsyncSession, now: datetime | None = None) -> int:
    """Trials ending within 3 days (platform context); once per trial end date."""
    now = now or datetime.now(UTC)
    created = 0
    rows = await session.execute(
        select(Subscription.id, Subscription.organization_id, Subscription.trial_ends_at).where(
            Subscription.status == SubscriptionStatus.TRIALING.value,
            Subscription.trial_ends_at.is_not(None),
            Subscription.trial_ends_at > now,
            Subscription.trial_ends_at <= now + TRIAL_WARNING,
        )
    )
    for sub_id, org_id, ends in rows.all():
        if ends is None:
            continue
        days = max(1, (ends - now).days + (1 if (ends - now).seconds else 0))
        created += await notify(
            session,
            org_id,
            await org_admins(session, org_id),
            Event(
                T.TRIAL_ENDING,
                f"Your trial ends in {days} day{'s' if days != 1 else ''}",
                f"The trial ends on {ends:%d %b %Y}. Choose a plan to keep processing calls.",
                "/organization",
                f"trial:{sub_id}:{ends:%Y-%m-%d}",
                True,
            ),
        )
    return created


async def pending_emails(
    session: AsyncSession, settings: Settings, *, limit: int = 100
) -> list[tuple[uuid.UUID, EmailMessage]]:
    """Claim pending notification emails (platform context) and build the messages."""
    rows = await session.execute(
        select(Notification, User.email, User.full_name)
        .join(User, User.id == Notification.user_id)
        .where(Notification.email_status == EmailStatus.PENDING.value)
        .order_by(Notification.created_at)
        .limit(limit)
        .with_for_update(of=Notification, skip_locked=True)
    )
    out = []
    base = settings.app_base_url.rstrip("/")
    for notification, email, name in rows.all():
        link = f"{base}{notification.link}" if notification.link else base
        out.append(
            (
                notification.id,
                EmailMessage(
                    to=email,
                    subject=f"CallMind AI: {notification.title}",
                    text=f"Hi {name},\n\n{notification.body}\n\nOpen: {link}\n\n"
                    "You get these emails because of your organization's notification "
                    "settings.\n",
                ),
            )
        )
    return out


async def mark_emails(
    session: AsyncSession, sent: list[uuid.UUID], failed: list[uuid.UUID]
) -> None:
    if sent:
        await session.execute(
            update(Notification)
            .where(Notification.id.in_(sent))
            .values(
                email_status=EmailStatus.SENT.value, email_attempts=Notification.email_attempts + 1
            )
        )
    if failed:
        await session.execute(
            update(Notification)
            .where(Notification.id.in_(failed))
            .values(email_attempts=Notification.email_attempts + 1)
        )
        await session.execute(
            update(Notification)
            .where(
                Notification.id.in_(failed),
                Notification.email_attempts >= MAX_EMAIL_ATTEMPTS,
            )
            .values(email_status=EmailStatus.FAILED.value)
        )
