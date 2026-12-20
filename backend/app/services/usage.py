"""Usage ledger (BIL-03) and the subscription view (BIL-04).

``record_job`` is called by the job runner after every successful job. It reads the result
that job stored (transcript, AI insight or evaluation) and appends one usage record. It never
raises: metering must not break processing. Monthly totals are in the organization's time
zone and leave out test-model usage (shown separately).
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import case, func, literal_column, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError, PermissionDeniedError
from app.core.permissions import P
from app.core.principal import Principal
from app.core.tenancy import TenantContext, tenant_session
from app.models import (
    AIInsight,
    Evaluation,
    Organization,
    Plan,
    ProcessingJob,
    Subscription,
    Transcript,
    UsageRecord,
    User,
)
from app.models.enums import JobKind, JobStatus, SubscriptionStatus, UsageKind, UserStatus
from app.services.jobs import JobContext
from app.services.plan_usage import allowance, minutes_used_this_month, storage_used_bytes

logger = logging.getLogger(__name__)

LIVE = (
    SubscriptionStatus.TRIALING.value,
    SubscriptionStatus.ACTIVE.value,
    SubscriptionStatus.PAST_DUE.value,
)


# --- recording --------------------------------------------------------------------------------


async def record_job(ctx: JobContext, tenant: TenantContext, job_id: uuid.UUID) -> None:
    try:
        async with tenant_session(ctx.factory, tenant) as session:
            if await _record(session, job_id):
                await session.commit()
    except Exception:  # metering must never break processing
        logger.exception("usage_record_failed", extra={"job_id": str(job_id)})


async def _record(session: AsyncSession, job_id: uuid.UUID) -> bool:
    job = await session.get(ProcessingJob, job_id)
    if job is None or job.status != JobStatus.SUCCEEDED.value or job.error_code is not None:
        return False
    since = job.started_at or job.created_at
    source: Transcript | AIInsight | Evaluation | None = None
    kind = None
    if job.kind == JobKind.TRANSCRIBE_CALL.value:
        source = await session.scalar(select(Transcript).where(Transcript.call_id == job.call_id))
        kind = UsageKind.TRANSCRIPTION
    elif job.kind == JobKind.ANALYZE_CALL.value:
        source = await session.scalar(select(AIInsight).where(AIInsight.call_id == job.call_id))
        kind = UsageKind.ANALYSIS
    elif job.kind == JobKind.EVALUATE_CALL.value:
        source = await session.scalar(
            select(Evaluation)
            .where(Evaluation.call_id == job.call_id)
            .order_by(Evaluation.created_at.desc())
            .limit(1)
        )
        kind = UsageKind.EVALUATION
    # Only a result this job wrote (an older one means the job stored nothing new).
    if source is None or kind is None or source.updated_at < since:
        return False
    values: dict[str, Any] = {
        "kind": kind.value,
        "provider": source.provider,
        "model": source.model,
        "is_test_data": source.is_test_data,
    }
    if isinstance(source, Transcript):
        values["audio_seconds"] = source.audio_seconds
    else:
        values["input_tokens"] = source.input_tokens
        values["output_tokens"] = source.output_tokens
        values["cost_usd_micros"] = source.cost_usd_micros
    await session.execute(
        insert(UsageRecord)
        .values(
            id=uuid.uuid4(),
            organization_id=job.organization_id,
            call_id=job.call_id,
            job_id=job.id,
            occurred_at=job.finished_at or datetime.now(UTC),
            **values,
        )
        .on_conflict_do_nothing(index_elements=["job_id", "kind"])
    )
    return True


# --- reading ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class UsageMonth:
    month: str  # YYYY-MM in the organization's time zone
    transcribed_minutes: Decimal
    analysis_tokens: int
    evaluation_tokens: int
    cost_usd: Decimal | None
    test_events: int


async def monthly_usage(
    session: AsyncSession, organization_id: uuid.UUID, tz: str, months: int = 6
) -> list[UsageMonth]:
    now = datetime.now(ZoneInfo(tz))
    first = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    y, m = first.year, first.month - (months - 1)
    while m <= 0:
        y, m = y - 1, m + 12
    start = first.replace(year=y, month=m).astimezone(UTC)
    month = func.to_char(func.timezone(tz, UsageRecord.occurred_at), "YYYY-MM")
    real = UsageRecord.is_test_data.is_(False)
    tokens = UsageRecord.input_tokens + UsageRecord.output_tokens

    def total(expr: Any, kind: UsageKind | None = None) -> Any:
        cond = real if kind is None else real & (UsageRecord.kind == kind.value)
        return func.coalesce(func.sum(case((cond, expr), else_=0)), 0)

    rows = await session.execute(
        select(
            month,
            total(UsageRecord.audio_seconds, UsageKind.TRANSCRIPTION),
            total(tokens, UsageKind.ANALYSIS),
            total(tokens, UsageKind.EVALUATION),
            func.sum(case((real, UsageRecord.cost_usd_micros))),
            func.count().filter(UsageRecord.is_test_data.is_(True)),
        )
        .where(UsageRecord.organization_id == organization_id, UsageRecord.occurred_at >= start)
        .group_by(literal_column("1"))
    )
    found = {r[0]: r for r in rows}
    result = []
    for i in range(months):
        yy, mm = y + (m - 1 + i) // 12, (m - 1 + i) % 12 + 1
        key = f"{yy:04d}-{mm:02d}"
        r = found.get(key)
        seconds, analysis, evaluation, micros, tests = r[1:] if r else (0, 0, 0, None, 0)
        result.append(
            UsageMonth(
                month=key,
                transcribed_minutes=(Decimal(seconds) / 60).quantize(Decimal("0.1")),
                analysis_tokens=int(analysis),
                evaluation_tokens=int(evaluation),
                cost_usd=None
                if micros is None
                else (Decimal(micros) / 1_000_000).quantize(Decimal("0.0001")),
                test_events=int(tests),
            )
        )
    return result


async def seats_used(session: AsyncSession, organization_id: uuid.UUID) -> int:
    used = await session.scalar(
        select(func.count())
        .select_from(User)
        .where(
            User.organization_id == organization_id,
            User.deleted_at.is_(None),
            User.status != UserStatus.DISABLED.value,
        )
    )
    return int(used or 0)


class SubscriptionService:
    """BIL-04: the organization's plan, status, billing period, limits and usage."""

    def __init__(self, session: AsyncSession, principal: Principal) -> None:
        if not principal.has(P.SUBSCRIPTION_READ) or principal.organization_id is None:
            raise PermissionDeniedError()
        self.session = session
        self.org_id = principal.organization_id

    async def overview(self) -> dict[str, Any]:
        return await subscription_overview(self.session, self.org_id)


async def subscription_overview(session: AsyncSession, org_id: uuid.UUID) -> dict[str, Any]:
    org = await session.get(Organization, org_id)
    if org is None:
        raise NotFoundError("Organization not found.")
    row = (
        await session.execute(
            select(Subscription, Plan)
            .join(Plan, Plan.id == Subscription.plan_id)
            .where(Subscription.organization_id == org_id)
            .order_by((Subscription.status.in_(LIVE)).desc(), Subscription.created_at.desc())
            .limit(1)
        )
    ).first()
    limits = await allowance(session, org_id)
    plans = (
        await session.scalars(
            select(Plan).where(Plan.is_active, Plan.is_public).order_by(Plan.sort_order)
        )
    ).all()
    sub, plan = (row[0], row[1]) if row else (None, None)
    return {
        "subscription": None
        if sub is None
        else {
            "status": sub.status,
            "plan_code": plan.code if plan else None,
            "plan_name": plan.name if plan else None,
            "trial_ends_at": sub.trial_ends_at,
            "current_period_start": sub.current_period_start,
            "current_period_end": sub.current_period_end,
            "cancel_at": sub.cancel_at,
        },
        "limits": dict(plan.limits) if plan else {},
        "usage": {
            "minutes_used": (await minutes_used_this_month(session, org_id)).quantize(
                Decimal("0.1")
            ),
            "minutes_limit": limits.monthly_minutes,
            "storage_used_bytes": await storage_used_bytes(session, org_id),
            "storage_limit_bytes": limits.storage_bytes,
            "seats_used": await seats_used(session, org_id),
            "seats_limit": plan.limits.get("seats") if plan else 0,
        },
        "history": [asdict(m) for m in await monthly_usage(session, org_id, org.timezone)],
        "plans": [
            {
                "code": p.code,
                "name": p.name,
                "description": p.description,
                "price_monthly_minor": p.price_monthly_minor,
                "currency": p.currency,
                "limits": dict(p.limits),
                "current": plan is not None and p.id == plan.id,
            }
            for p in plans
        ],
        # BIL-05: no payment gateway is configured, so nothing is charged online.
        "billing": {"mode": "manual_invoicing", "gateway": None},
    }
