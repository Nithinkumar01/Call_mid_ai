"""Version 1 API router. Feature routers are registered here as modules are built."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1.routes import auth, me, users

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(me.router)
api_router.include_router(users.router)
