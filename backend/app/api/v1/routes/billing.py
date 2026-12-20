"""Subscription and usage (BIL-03, BIL-04); reports and CSV export (RPT-01 to RPT-04, RPT-07)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, get_principal, get_rate_limiter, get_request_meta
from app.core.principal import Principal
from app.core.rate_limit import EXPORT_PER_USER, RateLimiter
from app.schemas.analytics import AnalyticsFilters
from app.schemas.billing import CriterionReportRow, QualityReport, SubscriptionOverview
from app.services.audit import RequestMeta
from app.services.reports import ReportService
from app.services.usage import SubscriptionService

router = APIRouter(tags=["billing", "reports"])
Filters = Annotated[AnalyticsFilters, Query()]


async def report_service(
    session: AsyncSession = Depends(get_db),
    meta: RequestMeta = Depends(get_request_meta),
    principal: Principal = Depends(get_principal),
) -> ReportService:
    return ReportService(session, meta, principal)  # checks reports:export + analytics:read


async def export_service(
    service: ReportService = Depends(report_service),
    principal: Principal = Depends(get_principal),
    limiter: RateLimiter = Depends(get_rate_limiter),
) -> ReportService:
    """CSV downloads: also limited per user (they read up to 50,000 rows)."""
    await limiter.hit(EXPORT_PER_USER, str(principal.user_id))
    return service


@router.get("/subscription", response_model=SubscriptionOverview)
async def subscription(
    session: AsyncSession = Depends(get_db), principal: Principal = Depends(get_principal)
) -> SubscriptionOverview:
    """Plan, status, billing period, limits, this month's usage and the last 6 months."""
    data = await SubscriptionService(session, principal).overview()
    return SubscriptionOverview.model_validate(data)


def _csv(name: str, body: Iterator[str], f: AnalyticsFilters) -> StreamingResponse:
    stamp = f"{f.date_from or ''}_{f.date_to or date.today()}".strip("_")
    return StreamingResponse(
        body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="callmind-{name}-{stamp}.csv"'},
    )


@router.get("/reports/agents.csv")
async def agents_csv(
    filters: Filters, service: ReportService = Depends(export_service)
) -> StreamingResponse:
    """RPT-01: agent performance."""
    return _csv("agents", await service.breakdown_csv(filters, "agents"), filters)


@router.get("/reports/teams.csv")
async def teams_csv(
    filters: Filters, service: ReportService = Depends(export_service)
) -> StreamingResponse:
    """RPT-02: team report."""
    return _csv("teams", await service.breakdown_csv(filters, "teams"), filters)


@router.get("/reports/calls.csv")
async def calls_csv(
    filters: Filters, service: ReportService = Depends(export_service)
) -> StreamingResponse:
    """RPT-03 / RPT-07: one row per call (newest first, at most 50,000)."""
    return _csv("calls", await service.calls_csv(filters), filters)


@router.get("/reports/quality", response_model=QualityReport)
async def quality(
    filters: Filters, service: ReportService = Depends(report_service)
) -> QualityReport:
    """RPT-04: results per scorecard criterion."""
    rows = await service.quality(filters)
    return QualityReport(
        rows=[CriterionReportRow.model_validate(r, from_attributes=True) for r in rows]
    )


@router.get("/reports/quality.csv")
async def quality_csv(
    filters: Filters, service: ReportService = Depends(export_service)
) -> StreamingResponse:
    return _csv("quality", await service.quality_csv(filters), filters)
