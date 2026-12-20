"""Reports and CSV export (RPT-01 to RPT-04, RPT-07).

Built on the analytics filters and role scope: a supervisor's report covers only their teams.
Needs ``reports:export`` (organization admins and supervisors). Platform admins don't export
tenant reports. Every export is written to the audit log. CSV cells that a spreadsheet would
run as a formula (starting with ``= + - @``, tab or CR) are prefixed with an apostrophe.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.errors import PermissionDeniedError
from app.core.permissions import P
from app.core.principal import Principal
from app.models import (
    AIInsight,
    Call,
    Evaluation,
    EvaluationScore,
    QATemplate,
    QATemplateVersion,
    Team,
    User,
)
from app.models.enums import CriterionResult
from app.schemas.analytics import AnalyticsFilters, Breakdown
from app.services.analytics import WHEN, AnalyticsService
from app.services.audit import AuditService, RequestMeta

MAX_CALL_ROWS = 50_000
_FORMULA = ("=", "+", "-", "@", "\t", "\r")


def safe(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    text = str(value)
    return "'" + text if text.startswith(_FORMULA) else text


def to_csv(header: list[str], rows: Iterable[Iterable[Any]]) -> Iterator[str]:
    """Stream CSV text (with a BOM so spreadsheet apps read UTF-8 names correctly)."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    buffer.write("\ufeff")
    writer.writerow(header)
    for row in rows:
        writer.writerow([safe(v) for v in row])
        if buffer.tell() > 64_000:
            yield buffer.getvalue()
            buffer.seek(0)
            buffer.truncate()
    yield buffer.getvalue()


@dataclass(frozen=True, slots=True)
class CriterionRow:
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


class ReportService(AnalyticsService):
    def __init__(self, session: AsyncSession, meta: RequestMeta, principal: Principal) -> None:
        if (
            principal.is_platform_admin
            or principal.organization_id is None
            or not principal.has(P.REPORTS_EXPORT, P.ANALYTICS_READ)
        ):
            raise PermissionDeniedError()
        super().__init__(session, principal)
        self.audit = AuditService(session, meta)

    async def _audited(self, report: str, f: AnalyticsFilters, rows: int) -> None:
        self.audit.record(
            "report.exported",
            organization_id=self.principal.organization_id,
            actor_user_id=self.principal.user_id,
            resource_type="report",
            details={
                "report": report,
                "rows": rows,
                **f.model_dump(mode="json", exclude_none=True),
            },
        )
        await self.session.commit()

    # --- RPT-01, RPT-02 ---------------------------------------------------------------------
    async def breakdown_csv(self, f: AnalyticsFilters, kind: str) -> Iterator[str]:
        result: Breakdown = await (self.agents(f) if kind == "agents" else self.teams(f))
        await self._audited(kind, f, len(result.rows))
        header = [
            "Agent" if kind == "agents" else "Team",
            "Calls",
            "Minutes",
            "QA evaluations",
            "Average QA %",
            "Critical failures",
            "Analysed calls",
            "Average sentiment (-1 to 1)",
            "Negative calls",
            "Escalations",
        ]
        rows = [
            [
                r.name,
                r.calls,
                r.total_minutes,
                r.evaluations,
                r.average_qa_percent,
                r.critical_failures,
                r.analysed,
                r.average_sentiment,
                r.negative_calls,
                r.escalations,
            ]
            for r in result.rows
        ]
        return to_csv(header, rows)

    # --- RPT-03 (list form), RPT-07 ---------------------------------------------------------
    async def calls_csv(self, f: AnalyticsFilters) -> Iterator[str]:
        r = await self._range(f)
        agent = aliased(User)
        latest_eval = (
            select(Evaluation.id)
            .where(Evaluation.call_id == Call.id)
            .order_by(Evaluation.created_at.desc())
            .limit(1)
            .correlate(Call)
            .scalar_subquery()
        )
        ev = Evaluation  # the analytics filters below refer to this table
        insight_ok = and_(AIInsight.call_id == Call.id, *self._insights(f))
        eval_ok = and_(ev.id == latest_eval, *self._evaluations(f))
        stmt = (
            select(
                func.to_char(func.timezone(r.tz, WHEN), "YYYY-MM-DD HH24:MI"),
                agent.full_name,
                Team.name,
                Call.direction,
                Call.language,
                Call.duration_seconds,
                Call.status,
                Call.customer_ref,
                Call.external_id,
                AIInsight.intent,
                AIInsight.customer_sentiment,
                AIInsight.sentiment_score,
                AIInsight.resolution_status,
                AIInsight.escalation_detected,
                ev.final_percent,
                ev.final_critical_failed,
                ev.status,
                func.coalesce(AIInsight.is_test_data, False)
                | func.coalesce(ev.is_test_data, False),
                Call.id,
            )
            .join(agent, agent.id == Call.agent_id)
            .outerjoin(Team, Team.id == Call.team_id)
            .outerjoin(AIInsight, insight_ok)
            .outerjoin(ev, eval_ok)
            .where(*self._where(f, r))
            .order_by(WHEN.desc(), Call.id)
            .limit(MAX_CALL_ROWS)
        )
        rows = (await self.session.execute(stmt)).all()
        await self._audited("calls", f, len(rows))
        header = [
            f"Started ({r.tz})",
            "Agent",
            "Team",
            "Direction",
            "Language",
            "Duration (s)",
            "Status",
            "Customer ref",
            "External ID",
            "Call reason",
            "Customer sentiment",
            "Sentiment score",
            "Resolution",
            "Escalated",
            "QA %",
            "Critical failure",
            "QA status",
            "Test data",
            "Call ID",
        ]
        return to_csv(header, (list(row) for row in rows))

    # --- RPT-04 -----------------------------------------------------------------------------
    async def quality(self, f: AnalyticsFilters) -> list[CriterionRow]:
        r = await self._range(f)
        result = EvaluationScore.final_result
        counts = [func.count().filter(result == v.value) for v in CriterionResult]
        # Every evaluation counts here, also one without an overall score (all undecided).
        test_data = [] if f.include_test_data else [Evaluation.is_test_data.is_(False)]
        stmt = (
            select(QATemplate.name, EvaluationScore.criterion_key, func.count(), *counts)
            .join(Evaluation, Evaluation.id == EvaluationScore.evaluation_id)
            .join(QATemplate, QATemplate.id == Evaluation.template_id)
            .join(Call, Call.id == Evaluation.call_id)
            .where(*self._where(f, r), *test_data)
            .group_by(QATemplate.name, EvaluationScore.criterion_key)
            .order_by(QATemplate.name, EvaluationScore.criterion_key)
        )
        rows = (await self.session.execute(stmt)).all()
        titles = await self._criterion_titles()
        out = []
        for name, key, total, *by in rows:
            tally = dict(zip(CriterionResult, (int(n) for n in by), strict=True))
            judged = (
                tally[CriterionResult.MET]
                + tally[CriterionResult.PARTIALLY_MET]
                + tally[CriterionResult.NOT_MET]
            )
            out.append(
                CriterionRow(
                    scorecard=name,
                    criterion_key=key,
                    criterion=titles.get((name, key), key),
                    evaluations=int(total),
                    met=tally[CriterionResult.MET],
                    partially_met=tally[CriterionResult.PARTIALLY_MET],
                    not_met=tally[CriterionResult.NOT_MET],
                    not_applicable=tally[CriterionResult.NOT_APPLICABLE],
                    insufficient_evidence=tally[CriterionResult.INSUFFICIENT_EVIDENCE],
                    pass_rate_percent=None
                    if judged == 0
                    else (Decimal(100 * tally[CriterionResult.MET]) / judged).quantize(
                        Decimal("0.1")
                    ),
                )
            )
        return out

    async def _criterion_titles(self) -> dict[tuple[str, str], str]:
        """Titles from each scorecard's latest version (keys are stable across versions)."""
        latest = (
            select(QATemplateVersion.template_id, func.max(QATemplateVersion.version).label("v"))
            .group_by(QATemplateVersion.template_id)
            .subquery()
        )
        rows = await self.session.execute(
            select(QATemplate.name, QATemplateVersion.criteria)
            .join(QATemplateVersion, QATemplateVersion.template_id == QATemplate.id)
            .join(
                latest,
                and_(
                    latest.c.template_id == QATemplateVersion.template_id,
                    latest.c.v == QATemplateVersion.version,
                ),
            )
        )
        titles: dict[tuple[str, str], str] = {}
        for name, criteria in rows:
            for c in criteria:
                titles[(name, str(c.get("key")))] = str(c.get("title") or c.get("key"))
        return titles

    async def quality_csv(self, f: AnalyticsFilters) -> Iterator[str]:
        rows = await self.quality(f)
        await self._audited("quality", f, len(rows))
        header = [
            "Scorecard",
            "Criterion key",
            "Criterion",
            "Evaluations",
            "Met",
            "Partly met",
            "Not met",
            "N/A",
            "Insufficient evidence",
            "Pass rate % (met of judged)",
        ]
        return to_csv(
            header,
            (
                [
                    q.scorecard,
                    q.criterion_key,
                    q.criterion,
                    q.evaluations,
                    q.met,
                    q.partially_met,
                    q.not_met,
                    q.not_applicable,
                    q.insufficient_evidence,
                    q.pass_rate_percent,
                ]
                for q in rows
            ),
        )
