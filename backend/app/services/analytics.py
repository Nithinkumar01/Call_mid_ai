"""Dashboards (Module 9: ANA-01 to ANA-11), computed live from indexed queries.

* **Scope (ANA-11)** is the calls scope: admins see the organization, supervisors their teams,
  agents themselves. Agents count only **finalized** QA evaluations, as everywhere else.
  Platform admins see aggregate figures across organizations (or one, ANA-10) but no per-agent
  or per-team breakdowns: no routine access to people's data.
* **Dates** are calendar days in the organization's time zone (UTC across organizations). A
  call belongs to the day it started, or the day it was uploaded if no start time was given.
* **Test data**: insights and evaluations produced by the development test models are left
  out unless ``include_test_data`` is set, and how many were left out is reported.
* "Processed" means transcribed or further; unfinished uploads aren't counted at all.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, Select, func, literal_column, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError, PermissionDeniedError
from app.core.permissions import P
from app.core.principal import DataScope, Principal
from app.models import AIInsight, Call, Evaluation, Organization, Team, User
from app.models.enums import CallStatus, EvaluationStatus
from app.schemas.analytics import (
    AnalyticsFilters,
    Breakdown,
    BreakdownRow,
    CallTotals,
    CountItem,
    EscalationPoint,
    EscalationSummary,
    ExcludedTestData,
    Granularity,
    Overview,
    QAPoint,
    QASummary,
    RangeInfo,
    SentimentPoint,
    SentimentSummary,
    UsageSummary,
)
from app.services.calls import scope_filter
from app.services.plan_usage import allowance, minutes_used_this_month, storage_used_bytes

DEFAULT_DAYS = 30
DAILY_UP_TO_DAYS = 62
SENTIMENTS = ("positive", "neutral", "negative", "mixed")
PROCESSED = (CallStatus.TRANSCRIBED.value, CallStatus.ANALYZED.value, CallStatus.COMPLETED.value)
IN_PROGRESS = (
    CallStatus.UPLOADED.value,
    CallStatus.QUEUED.value,
    CallStatus.TRANSCRIBING.value,
    CallStatus.ANALYZING.value,
    CallStatus.EVALUATING.value,
)
WHEN = func.coalesce(Call.started_at, Call.created_at)
# Constant JSON paths (never built from input).
COMPLAINTS: ColumnElement[Any] = literal_column(
    """'$.outcome.issues[*] ? (@.kind == "complaint")'::jsonpath"""
)
OBJECTIONS: ColumnElement[Any] = literal_column(
    """'$.outcome.issues[*] ? (@.kind == "objection")'::jsonpath"""
)
TWO = Decimal("0.01")


def _dec(value: Any, places: Decimal = TWO) -> Decimal | None:
    return None if value is None else Decimal(value).quantize(places)


@dataclass(frozen=True, slots=True)
class _Range:
    organization_id: uuid.UUID | None
    tz: str
    first: date
    last: date
    start: datetime
    end: datetime
    granularity: Granularity

    def info(self) -> RangeInfo:
        return RangeInfo(
            date_from=self.first, date_to=self.last, timezone=self.tz, granularity=self.granularity
        )

    def periods(self) -> list[date]:
        if self.granularity == "day":
            return [
                self.first + timedelta(days=i) for i in range((self.last - self.first).days + 1)
            ]
        monday = self.first - timedelta(days=self.first.weekday())
        out = []
        while monday <= self.last:
            out.append(monday)
            monday += timedelta(days=7)
        return out


class AnalyticsService:
    def __init__(self, session: AsyncSession, principal: Principal) -> None:
        if not principal.has(P.ANALYTICS_READ):
            raise PermissionDeniedError()
        self.session = session
        self.principal = principal
        self.platform = principal.is_platform_admin

    # --- shared filters ---------------------------------------------------------------------
    async def _range(self, f: AnalyticsFilters) -> _Range:
        org_id = self.principal.organization_id
        if self.platform:
            org_id = f.organization_id
        elif f.organization_id is not None and f.organization_id != org_id:
            raise PermissionDeniedError("Only platform admins can choose an organization.")
        tz = "UTC"
        if org_id is not None:
            org_tz = await self.session.scalar(
                select(Organization.timezone).where(Organization.id == org_id)
            )
            if org_tz is None:
                raise NotFoundError("Organization not found.")
            tz = org_tz
        zone = ZoneInfo(tz)
        today = datetime.now(zone).date()
        last = f.date_to or (
            today if f.date_from is None else f.date_from + timedelta(days=DEFAULT_DAYS - 1)
        )
        first = f.date_from or last - timedelta(days=DEFAULT_DAYS - 1)
        start = datetime.combine(first, time(0), zone).astimezone(UTC)
        end = datetime.combine(last + timedelta(days=1), time(0), zone).astimezone(UTC)
        days = (last - first).days + 1
        return _Range(
            org_id, tz, first, last, start, end, "day" if days <= DAILY_UP_TO_DAYS else "week"
        )

    def _where(self, f: AnalyticsFilters, r: _Range) -> list[ColumnElement[bool]]:
        conditions: list[ColumnElement[bool]] = [
            Call.deleted_at.is_(None),
            Call.status != CallStatus.UPLOADING.value,
            r.start <= WHEN,
            r.end > WHEN,
        ]
        if r.organization_id is not None:
            conditions.append(Call.organization_id == r.organization_id)
        if not self.platform:
            visible = scope_filter(self.principal)
            if visible is not None:
                conditions.append(visible)
        for column, value in (
            (Call.team_id, f.team_id),
            (Call.agent_id, f.agent_id),
            (Call.branch_id, f.branch_id),
            (Call.direction, f.direction),
            (Call.language, f.language),
        ):
            if value is not None:
                conditions.append(column == value)
        return conditions

    def _bucket(self, r: _Range) -> ColumnElement[Any]:
        return func.date(func.date_trunc(r.granularity, func.timezone(r.tz, WHEN)))

    def _evaluations(self, f: AnalyticsFilters) -> list[ColumnElement[bool]]:
        conditions: list[ColumnElement[bool]] = [Evaluation.final_percent.is_not(None)]
        if not f.include_test_data:
            conditions.append(Evaluation.is_test_data.is_(False))
        if self.principal.scope is DataScope.OWN:
            conditions.append(Evaluation.status == EvaluationStatus.FINALIZED.value)
        return conditions

    def _insights(self, f: AnalyticsFilters) -> list[ColumnElement[bool]]:
        return [] if f.include_test_data else [AIInsight.is_test_data.is_(False)]

    # --- overview ---------------------------------------------------------------------------
    async def overview(self, f: AnalyticsFilters) -> Overview:
        r = await self._range(f)
        where = self._where(f, r)
        bucket = self._bucket(r)
        periods = r.periods()

        totals = (
            await self.session.execute(
                select(
                    func.count(),
                    func.count().filter(Call.status.in_(PROCESSED)),
                    func.count().filter(Call.status.in_(IN_PROGRESS)),
                    func.count().filter(Call.status == CallStatus.FAILED.value),
                    func.coalesce(func.sum(Call.duration_seconds), 0),
                    func.avg(Call.duration_seconds),
                ).where(*where)
            )
        ).one()
        calls = CallTotals(
            total=totals[0],
            processed=totals[1],
            in_progress=totals[2],
            failed=totals[3],
            total_minutes=(Decimal(totals[4]) / 60).quantize(Decimal("0.1")),
            average_duration_seconds=_dec(totals[5], Decimal("1")),
        )

        qa = await self._qa(f, where, bucket, periods)
        sentiment, escalations = await self._sentiment(f, where, bucket, periods)
        insight_where = [*where, *self._insights(f)]
        intents = await self._counts(
            select(func.coalesce(AIInsight.intent, "unknown"), func.count())
            .join(Call, Call.id == AIInsight.call_id)
            .where(*insight_where)
            .group_by(literal_column("1"))
        )
        complaints = await self._issues(insight_where, COMPLAINTS)
        objections = await self._issues(insight_where, OBJECTIONS)
        excluded = ExcludedTestData(insights=0, evaluations=0)
        if not f.include_test_data:
            excluded = ExcludedTestData(
                insights=await self._count(
                    select(func.count())
                    .select_from(AIInsight)
                    .join(Call, Call.id == AIInsight.call_id)
                    .where(*where, AIInsight.is_test_data.is_(True))
                ),
                evaluations=await self._count(
                    select(func.count())
                    .select_from(Evaluation)
                    .join(Call, Call.id == Evaluation.call_id)
                    .where(*where, Evaluation.is_test_data.is_(True))
                ),
            )
        return Overview(
            range=r.info(),
            calls=calls,
            qa=qa,
            sentiment=sentiment,
            intents=intents,
            complaints_by_reason=complaints,
            objections_by_reason=objections,
            escalations=escalations,
            usage=await self._usage(r),
            excluded_test_data=excluded,
        )

    async def _count(self, stmt: Select[Any]) -> int:
        return int(await self.session.scalar(stmt) or 0)

    async def _counts(self, stmt: Select[str, Any], limit: int = 10) -> list[CountItem]:
        rows = await self.session.execute(
            stmt.order_by(literal_column("2").desc(), literal_column("1")).limit(limit)
        )
        return [CountItem(name=str(name), count=int(n)) for name, n in rows if n]

    async def _issues(
        self, where: list[ColumnElement[bool]], path: ColumnElement[Any]
    ) -> list[CountItem]:
        """Complaints or objections, counted by the reason (intent) of the call they came from.
        Their own descriptions are free text, so they aren't grouped."""
        n = func.jsonb_array_length(func.jsonb_path_query_array(AIInsight.result, path))
        reason = func.coalesce(AIInsight.intent, "unknown")
        return await self._counts(
            select(reason, func.sum(n))
            .join(Call, Call.id == AIInsight.call_id)
            .where(*where)
            .group_by(literal_column("1"))
            .having(func.sum(n) > 0)
        )

    async def _qa(
        self,
        f: AnalyticsFilters,
        where: list[ColumnElement[bool]],
        bucket: ColumnElement[Any],
        periods: list[date],
    ) -> QASummary:
        conditions = [*where, *self._evaluations(f)]
        base = select().select_from(Evaluation).join(Call, Call.id == Evaluation.call_id)
        row = (
            await self.session.execute(
                base.add_columns(
                    func.count(),
                    func.count().filter(Evaluation.status == EvaluationStatus.FINALIZED.value),
                    func.avg(Evaluation.final_percent),
                    func.count().filter(Evaluation.final_critical_failed.is_(True)),
                ).where(*conditions)
            )
        ).one()
        by_period = {
            p: (n, avg)
            for p, n, avg in await self.session.execute(
                base.add_columns(bucket, func.count(), func.avg(Evaluation.final_percent))
                .where(*conditions)
                .group_by(literal_column("1"))
            )
        }
        return QASummary(
            evaluations=row[0],
            finalized=row[1],
            average_percent=_dec(row[2]),
            critical_failures=row[3],
            trend=[
                QAPoint(
                    period=p,
                    evaluations=by_period.get(p, (0, None))[0],
                    average_percent=_dec(by_period.get(p, (0, None))[1]),
                )
                for p in periods
            ],
        )

    async def _sentiment(
        self,
        f: AnalyticsFilters,
        where: list[ColumnElement[bool]],
        bucket: ColumnElement[Any],
        periods: list[date],
    ) -> tuple[SentimentSummary, EscalationSummary]:
        conditions = [*where, *self._insights(f)]
        base = select().select_from(AIInsight).join(Call, Call.id == AIInsight.call_id)
        row = (
            await self.session.execute(
                base.add_columns(
                    func.count(),
                    func.avg(AIInsight.sentiment_score),
                    func.count().filter(AIInsight.escalation_detected.is_(True)),
                ).where(*conditions)
            )
        ).one()
        distribution = dict.fromkeys(SENTIMENTS, 0)
        trend = {p: SentimentPoint(period=p) for p in periods}
        rows = await self.session.execute(
            base.add_columns(bucket, AIInsight.customer_sentiment, func.count())
            .where(*conditions, AIInsight.customer_sentiment.in_(SENTIMENTS))
            .group_by(literal_column("1"), literal_column("2"))
        )
        for period, label, n in rows:
            distribution[label] += n
            if period in trend:
                setattr(trend[period], label, n)
        escalation_rows = {
            p: (n, e)
            for p, n, e in await self.session.execute(
                base.add_columns(
                    bucket,
                    func.count(),
                    func.count().filter(AIInsight.escalation_detected.is_(True)),
                )
                .where(*conditions)
                .group_by(literal_column("1"))
            )
        }
        analysed, escalated = row[0], row[2]
        return (
            SentimentSummary(
                analysed=analysed,
                distribution=distribution,
                average_score=_dec(row[1], Decimal("0.001")),
                trend=[trend[p] for p in periods],
            ),
            EscalationSummary(
                analysed=analysed,
                escalated=escalated,
                rate_percent=_dec(Decimal(escalated) * 100 / analysed) if analysed else None,
                trend=[
                    EscalationPoint(
                        period=p,
                        analysed=escalation_rows.get(p, (0, 0))[0],
                        escalated=escalation_rows.get(p, (0, 0))[1],
                    )
                    for p in periods
                ],
            ),
        )

    async def _usage(self, r: _Range) -> UsageSummary | None:
        """Whole-organization usage this month, for those who manage the subscription."""
        if r.organization_id is None:
            return None
        if not (self.platform or self.principal.scope is DataScope.ORGANIZATION):
            return None
        if not self.principal.has(P.SUBSCRIPTION_READ):
            return None
        plan = await allowance(self.session, r.organization_id)
        return UsageSummary(
            minutes_used=(await minutes_used_this_month(self.session, r.organization_id)).quantize(
                Decimal("0.1")
            ),
            minutes_limit=plan.monthly_minutes,
            storage_used_bytes=await storage_used_bytes(self.session, r.organization_id),
            storage_limit_bytes=plan.storage_bytes,
        )

    # --- breakdowns (ANA-04, ANA-05) --------------------------------------------------------
    async def agents(self, f: AnalyticsFilters) -> Breakdown:
        return await self._breakdown(f, Call.agent_id, "agent")

    async def teams(self, f: AnalyticsFilters) -> Breakdown:
        return await self._breakdown(f, Call.team_id, "team")

    async def _breakdown(self, f: AnalyticsFilters, key: Any, kind: str) -> Breakdown:
        if self.platform:
            raise PermissionDeniedError(
                "Per-agent and per-team figures are for the organization's own staff."
            )
        r = await self._range(f)
        where = self._where(f, r)
        calls = {
            k: (n, s)
            for k, n, s in await self.session.execute(
                select(key, func.count(), func.coalesce(func.sum(Call.duration_seconds), 0))
                .where(*where)
                .group_by(key)
            )
        }
        qa = {
            k: (n, avg, crit)
            for k, n, avg, crit in await self.session.execute(
                select(
                    key,
                    func.count(),
                    func.avg(Evaluation.final_percent),
                    func.count().filter(Evaluation.final_critical_failed.is_(True)),
                )
                .select_from(Evaluation)
                .join(Call, Call.id == Evaluation.call_id)
                .where(*where, *self._evaluations(f))
                .group_by(key)
            )
        }
        insights = {
            k: (n, avg, neg, esc)
            for k, n, avg, neg, esc in await self.session.execute(
                select(
                    key,
                    func.count(),
                    func.avg(AIInsight.sentiment_score),
                    func.count().filter(AIInsight.customer_sentiment == "negative"),
                    func.count().filter(AIInsight.escalation_detected.is_(True)),
                )
                .select_from(AIInsight)
                .join(Call, Call.id == AIInsight.call_id)
                .where(*where, *self._insights(f))
                .group_by(key)
            )
        }
        ids = [k for k in calls if k is not None]
        if kind == "agent":
            names = dict(
                (
                    await self.session.execute(
                        select(User.id, User.full_name).where(User.id.in_(ids))
                    )
                ).all()
            )
        else:
            names = dict(
                (
                    await self.session.execute(select(Team.id, Team.name).where(Team.id.in_(ids)))
                ).all()
            )
        rows = []
        for k, (n, seconds) in calls.items():
            q = qa.get(k, (0, None, 0))
            s = insights.get(k, (0, None, 0, 0))
            rows.append(
                BreakdownRow(
                    id=k,
                    name=names.get(k, "No team") if k is not None else "No team",
                    calls=n,
                    total_minutes=(Decimal(seconds) / 60).quantize(Decimal("0.1")),
                    evaluations=q[0],
                    average_qa_percent=_dec(q[1]),
                    critical_failures=q[2],
                    analysed=s[0],
                    average_sentiment=_dec(s[1], Decimal("0.001")),
                    negative_calls=s[2],
                    escalations=s[3],
                )
            )
        # Leaderboard order: QA score first (unscored last), then volume, then name.
        rows.sort(
            key=lambda x: (
                x.average_qa_percent is None,
                -(x.average_qa_percent or 0),
                -x.calls,
                x.name,
            )
        )
        return Breakdown(range=r.info(), rows=rows)
