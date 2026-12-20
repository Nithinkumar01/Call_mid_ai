"""Version 1 API router. Feature routers are registered here as modules are built."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1.routes import (
    ai_settings,
    analytics,
    auth,
    billing,
    branches,
    calls,
    me,
    notifications,
    organization,
    platform,
    qa,
    teams,
    users,
)

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(me.router)
api_router.include_router(users.router)
api_router.include_router(organization.router)
api_router.include_router(branches.router)
api_router.include_router(teams.router)
api_router.include_router(calls.router)
api_router.include_router(platform.router)
api_router.include_router(ai_settings.router)
api_router.include_router(qa.router)
api_router.include_router(analytics.router)
api_router.include_router(notifications.router)
api_router.include_router(billing.router)
