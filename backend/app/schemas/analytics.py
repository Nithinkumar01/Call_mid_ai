"""Dashboards and analytics (Module 9: ANA-01 to ANA-11)."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.schemas.call import Direction

Granularity = Literal["day", "week"]
MAX_RANGE_DAYS = 366


class AnalyticsFilters(BaseModel):
    """ANA-10. Dates are inclusive calendar days in the organization's time zone; the default is
    the last 30 days. ``organization_id`` is for platform admins only."""

    date_from: date | None = None
    date_to: date | None = None
    team_id: uuid.UUID | None = None
    agent_id: uuid.UUID | None = None
    branch_id: uuid.UUID | None = None
    direction: Direction | None = None
    language: str | None = Field(default=None, max_length=10)
    organization_id: uuid.UUID | None = None
    # Results from the development test models are left out unless asked for.
    include_test_data: bool = False

    @model_validator(mode="after")
    def _range(self) -> AnalyticsFilters:
        if self.date_from and self.date_to:
            if self.date_to < self.date_from:
                raise ValueError("date_to is before date_from")
            if (self.date_to - self.date_from).days >= MAX_RANGE_DAYS:
                raise ValueError(f"The range can be at most {MAX_RANGE_DAYS} days")
        return self


class RangeInfo(BaseModel):
    date_from: date
    date_to: date
    timezone: str
    granularity: Granularity


class CallTotals(BaseModel):
    total: int  # calls with an upload that finished (unfinished uploads aren't counted)
    processed: int  # transcribed, analysed or completed
    in_progress: int
    failed: int
    total_minutes: Decimal
    average_duration_seconds: Decimal | None


class QAPoint(BaseModel):
    period: date
    evaluations: int
    average_percent: Decimal | None


class QASummary(BaseModel):
    evaluations: int
    finalized: int
    average_percent: Decimal | None
    critical_failures: int
    trend: list[QAPoint]


class SentimentPoint(BaseModel):
    period: date
    positive: int = 0
    neutral: int = 0
    negative: int = 0
    mixed: int = 0


class SentimentSummary(BaseModel):
    analysed: int
    distribution: dict[str, int]
    average_score: Decimal | None
    trend: list[SentimentPoint]


class CountItem(BaseModel):
    name: str
    count: int


class EscalationPoint(BaseModel):
    period: date
    analysed: int
    escalated: int


class EscalationSummary(BaseModel):
    analysed: int
    escalated: int
    rate_percent: Decimal | None
    trend: list[EscalationPoint]


class UsageSummary(BaseModel):
    """ANA-09: this month (organization time zone) against the plan. ``None`` = unlimited."""

    minutes_used: Decimal
    minutes_limit: int | None
    storage_used_bytes: int
    storage_limit_bytes: int | None


class ExcludedTestData(BaseModel):
    insights: int
    evaluations: int


class Overview(BaseModel):
    range: RangeInfo
    calls: CallTotals
    qa: QASummary
    sentiment: SentimentSummary
    intents: list[CountItem]
    complaints_by_reason: list[CountItem]
    objections_by_reason: list[CountItem]
    escalations: EscalationSummary
    usage: UsageSummary | None  # organization admins (and platform admins for one organization)
    excluded_test_data: ExcludedTestData


class BreakdownRow(BaseModel):
    id: uuid.UUID | None  # None: calls with no team
    name: str
    calls: int
    total_minutes: Decimal
    evaluations: int
    average_qa_percent: Decimal | None
    critical_failures: int
    analysed: int
    average_sentiment: Decimal | None
    negative_calls: int
    escalations: int


class Breakdown(BaseModel):
    range: RangeInfo
    rows: list[BreakdownRow]
