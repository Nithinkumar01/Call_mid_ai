"""Organizations (tenants), subscription plans, subscriptions and branches."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import (
    Base,
    SoftDeleteMixin,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
)
from app.models.enums import Industry, OrganizationStatus, SubscriptionStatus, check_in

DEFAULT_RETENTION_DAYS_AUDIO = 90
DEFAULT_RETENTION_DAYS_TRANSCRIPT = 365


class Organization(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    """A customer organization — the tenant boundary for all data."""

    __tablename__ = "organizations"
    __table_args__ = (
        CheckConstraint(check_in("status", OrganizationStatus), name="status"),
        CheckConstraint(check_in("industry", Industry), name="industry"),
        CheckConstraint("slug ~ '^[a-z0-9](?:[a-z0-9-]{1,61}[a-z0-9])?$'", name="slug_format"),
        CheckConstraint("country ~ '^[A-Z]{2}$'", name="country_iso2"),
        CheckConstraint("retention_days_audio BETWEEN 1 AND 3650", name="retention_audio"),
        CheckConstraint(
            "retention_days_transcript BETWEEN 1 AND 3650", name="retention_transcript"
        ),
        Index("ix_organizations_status", "status"),
    )

    name: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(63), unique=True)
    industry: Mapped[str] = mapped_column(String(32), default=Industry.OTHER.value)
    country: Mapped[str] = mapped_column(String(2), default="IN")
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Kolkata")
    default_language: Mapped[str] = mapped_column(String(10), default="en")
    status: Mapped[str] = mapped_column(String(20), default=OrganizationStatus.TRIAL.value)
    settings: Mapped[dict[str, Any]] = mapped_column(default=dict, server_default=text("'{}'"))
    retention_days_audio: Mapped[int] = mapped_column(Integer, default=DEFAULT_RETENTION_DAYS_AUDIO)
    retention_days_transcript: Mapped[int] = mapped_column(
        Integer, default=DEFAULT_RETENTION_DAYS_TRANSCRIPT
    )
    suspended_at: Mapped[datetime | None] = mapped_column(default=None)
    suspended_reason: Mapped[str | None] = mapped_column(String(500), default=None)
    # ORG-01: the logo lives in private storage; the API serves short-lived signed URLs.
    logo_storage_key: Mapped[str | None] = mapped_column(String(512), default=None)
    logo_updated_at: Mapped[datetime | None] = mapped_column(default=None)


class Plan(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Subscription plan catalogue (global reference data, not tenant-owned).

    ``price_monthly_minor`` is in minor currency units (paise for INR). NULL means the price has
    not been set yet / contact sales — billing must not charge a plan without a price.
    ``limits`` keys: seats, monthly_minutes, storage_gb, max_retention_days, max_file_mb.
    """

    __tablename__ = "plans"
    __table_args__ = (
        CheckConstraint("price_monthly_minor IS NULL OR price_monthly_minor >= 0", name="price"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_iso"),
    )

    code: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str | None] = mapped_column(Text, default=None)
    price_monthly_minor: Mapped[int | None] = mapped_column(BigInteger, default=None)
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    trial_days: Mapped[int] = mapped_column(Integer, default=0)
    limits: Mapped[dict[str, Any]] = mapped_column(default=dict, server_default=text("'{}'"))
    features: Mapped[dict[str, Any]] = mapped_column(default=dict, server_default=text("'{}'"))
    is_public: Mapped[bool] = mapped_column(Boolean, default=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)


class Subscription(UUIDPrimaryKeyMixin, TimestampMixin, TenantMixin, Base):
    __tablename__ = "subscriptions"
    __table_args__ = (
        CheckConstraint(check_in("status", SubscriptionStatus), name="status"),
        # At most one live subscription per organization.
        Index(
            "uq_subscriptions_one_live_per_org",
            "organization_id",
            unique=True,
            postgresql_where=text("status IN ('trialing', 'active', 'past_due')"),
        ),
    )

    plan_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("plans.id", ondelete="RESTRICT"))
    status: Mapped[str] = mapped_column(String(20), default=SubscriptionStatus.TRIALING.value)
    trial_ends_at: Mapped[datetime | None] = mapped_column(default=None)
    current_period_start: Mapped[datetime | None] = mapped_column(default=None)
    current_period_end: Mapped[datetime | None] = mapped_column(default=None)
    cancel_at: Mapped[datetime | None] = mapped_column(default=None)
    cancelled_at: Mapped[datetime | None] = mapped_column(default=None)
    gateway: Mapped[str | None] = mapped_column(String(32), default=None)
    gateway_customer_id: Mapped[str | None] = mapped_column(String(255), default=None)
    gateway_subscription_id: Mapped[str | None] = mapped_column(String(255), default=None)


class Branch(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, TenantMixin, Base):
    """A physical or logical location within an organization."""

    __tablename__ = "branches"
    __table_args__ = (
        Index(
            "uq_branches_org_code",
            "organization_id",
            "code",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        # Target of composite (organization_id, branch_id) foreign keys from tenant tables.
        UniqueConstraint("organization_id", "id", name="uq_branches_org_id"),
    )

    name: Mapped[str] = mapped_column(String(200))
    code: Mapped[str] = mapped_column(String(32))
    address: Mapped[str | None] = mapped_column(Text, default=None)
    city: Mapped[str | None] = mapped_column(String(100), default=None)
    phone: Mapped[str | None] = mapped_column(String(32), default=None)
    timezone: Mapped[str | None] = mapped_column(String(64), default=None)
