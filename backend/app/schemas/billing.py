"""Subscription, usage, reports and the platform job monitor (Module 10)."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints


class SubscriptionInfo(BaseModel):
    status: str
    plan_code: str | None
    plan_name: str | None
    trial_ends_at: datetime | None
    current_period_start: datetime | None
    current_period_end: datetime | None
    cancel_at: datetime | None


class CurrentUsage(BaseModel):
    minutes_used: Decimal
    minutes_limit: int | None  # None = unlimited
    storage_used_bytes: int
    storage_limit_bytes: int | None
    seats_used: int
    seats_limit: int | None


class UsageMonthOut(BaseModel):
    month: str
    transcribed_minutes: Decimal
    analysis_tokens: int
    evaluation_tokens: int
    cost_usd: Decimal | None  # estimated from the AI settings' prices; None = no price set
    test_events: int


class PlanOut(BaseModel):
    code: str
    name: str
    description: str | None
    price_monthly_minor: int | None  # None = price not set yet
    currency: str
    limits: dict[str, Any]
    current: bool


class BillingInfo(BaseModel):
    mode: Literal["manual_invoicing", "gateway"]
    gateway: str | None


class SubscriptionOverview(BaseModel):
    subscription: SubscriptionInfo | None
    limits: dict[str, Any]
    usage: CurrentUsage
    history: list[UsageMonthOut]
    plans: list[PlanOut]
    billing: BillingInfo


class ChangeSubscriptionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plan_code: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]
    status: Literal["trialing", "active", "past_due", "cancelled"]
    period_end: datetime | None = None  # active / past due; default: 30 days
    trial_ends_at: datetime | None = None  # trialing; default: the plan's trial length
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]


class CriterionReportRow(BaseModel):
    scorecard: str
    criterion_key: str
    criterion: str
    evaluations: int
    met: int
    partially_met: int
    not_met: int
    not_applicable: int
    insufficient_evidence: int
    pass_rate_percent: Decimal | None


class QualityReport(BaseModel):
    rows: list[CriterionReportRow]


class PlatformJob(BaseModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    organization_name: str
    call_id: uuid.UUID
    call_status: str
    kind: str
    status: str
    attempts: int
    error_code: str | None
    error_message: str | None
    created_at: datetime
    finished_at: datetime | None
    retryable: bool


class PlatformJobPage(BaseModel):
    items: list[PlatformJob]
    total: int
    page: int
    page_size: int
    failed_by_error: dict[str, int]
