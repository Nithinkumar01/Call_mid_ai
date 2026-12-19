"""Plan allowances for recordings and the usage they are checked against (REC-01).

Used by the API before an upload starts and by the worker once the real duration is known.
``None`` always means "unlimited".
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Organization, Plan, Recording, Subscription
from app.models.enums import RecordingStatus, SubscriptionStatus

MB = 1024 * 1024
GB = 1024 * MB

_LIVE = (
    SubscriptionStatus.TRIALING.value,
    SubscriptionStatus.ACTIVE.value,
    SubscriptionStatus.PAST_DUE.value,
)
# Recordings that occupy (or are about to occupy) storage.
_STORED = (
    RecordingStatus.PENDING.value,
    RecordingStatus.UPLOADED.value,
    RecordingStatus.VERIFIED.value,
)


@dataclass(frozen=True, slots=True)
class Allowance:
    has_plan: bool
    max_file_bytes: int | None
    storage_bytes: int | None
    monthly_minutes: int | None


def _limit(value: object, unit: int = 1) -> int | None:
    return int(value) * unit if isinstance(value, int) else None


async def allowance(session: AsyncSession, organization_id: uuid.UUID) -> Allowance:
    plan = await session.scalar(
        select(Plan)
        .join(Subscription, Subscription.plan_id == Plan.id)
        .where(
            Subscription.organization_id == organization_id,
            Subscription.status.in_(_LIVE),
        )
        .limit(1)
    )
    if plan is None:
        return Allowance(False, 0, 0, 0)
    limits = plan.limits
    return Allowance(
        has_plan=True,
        max_file_bytes=_limit(limits.get("max_file_mb"), MB),
        storage_bytes=_limit(limits.get("storage_gb"), GB),
        monthly_minutes=_limit(limits.get("monthly_minutes")),
    )


async def storage_used_bytes(session: AsyncSession, organization_id: uuid.UUID) -> int:
    size = func.coalesce(Recording.size_bytes, Recording.declared_size_bytes)
    total = await session.scalar(
        select(func.coalesce(func.sum(size), 0)).where(
            Recording.organization_id == organization_id, Recording.status.in_(_STORED)
        )
    )
    return int(total or 0)


async def month_start(session: AsyncSession, organization_id: uuid.UUID) -> datetime:
    """Start of the current month in the organization's own timezone."""
    tz_name = await session.scalar(
        select(Organization.timezone).where(Organization.id == organization_id)
    )
    tz = ZoneInfo(tz_name or "UTC")
    now = datetime.now(tz)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)


async def minutes_used_this_month(
    session: AsyncSession, organization_id: uuid.UUID, *, exclude: uuid.UUID | None = None
) -> Decimal:
    """Minutes of audio accepted this month. Purged audio still counts: it was processed."""
    start = await month_start(session, organization_id)
    stmt = select(func.coalesce(func.sum(Recording.duration_seconds), 0)).where(
        Recording.organization_id == organization_id,
        Recording.status.in_((RecordingStatus.VERIFIED.value, RecordingStatus.PURGED.value)),
        Recording.verified_at >= start,
    )
    if exclude is not None:
        stmt = stmt.where(Recording.id != exclude)
    seconds = Decimal(await session.scalar(stmt) or 0)
    return seconds / 60
