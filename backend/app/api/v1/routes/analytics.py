"""Dashboards and analytics (Module 9)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, get_principal
from app.core.principal import Principal
from app.schemas.analytics import AnalyticsFilters, Breakdown, Overview
from app.services.analytics import AnalyticsService

router = APIRouter(prefix="/analytics", tags=["analytics"])
Filters = Annotated[AnalyticsFilters, Query()]


async def analytics_service(
    session: AsyncSession = Depends(get_db), principal: Principal = Depends(get_principal)
) -> AnalyticsService:
    return AnalyticsService(session, principal)  # checks analytics:read


@router.get("/overview", response_model=Overview)
async def overview(
    filters: Filters, service: AnalyticsService = Depends(analytics_service)
) -> Overview:
    """Totals, QA, sentiment, reasons, escalations and usage for the chosen range (ANA-01..09)."""
    return await service.overview(filters)


@router.get("/agents", response_model=Breakdown)
async def agents(
    filters: Filters, service: AnalyticsService = Depends(analytics_service)
) -> Breakdown:
    """The agent leaderboard (ANA-04): highest average QA score first."""
    return await service.agents(filters)


@router.get("/teams", response_model=Breakdown)
async def teams(
    filters: Filters, service: AnalyticsService = Depends(analytics_service)
) -> Breakdown:
    """Team comparison (ANA-05)."""
    return await service.teams(filters)
