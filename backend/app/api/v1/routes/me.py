"""The signed-in user's profile, password and sessions."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_auth_service, get_db, get_principal, get_request_meta
from app.core.principal import Principal
from app.schemas.auth import ChangePasswordRequest, MeResponse, SessionInfo, UpdateMeRequest
from app.services.audit import RequestMeta
from app.services.auth import AuthService
from app.services.profile import ProfileService

router = APIRouter(prefix="/me", tags=["me"])


def _profile(
    session: AsyncSession = Depends(get_db),
    principal: Principal = Depends(get_principal),
    meta: RequestMeta = Depends(get_request_meta),
) -> ProfileService:
    return ProfileService(session, principal, meta)


@router.get("", response_model=MeResponse)
async def get_me(service: ProfileService = Depends(_profile)) -> MeResponse:
    return await service.me()


@router.patch("", response_model=MeResponse)
async def update_me(
    body: UpdateMeRequest, service: ProfileService = Depends(_profile)
) -> MeResponse:
    return await service.update(body)


@router.post("/password", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(
    body: ChangePasswordRequest,
    principal: Principal = Depends(get_principal),
    auth: AuthService = Depends(get_auth_service),
) -> Response:
    """Change password; every other session is signed out."""
    await auth.change_password(principal, body.current_password, body.new_password)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/sessions", response_model=list[SessionInfo])
async def list_sessions(service: ProfileService = Depends(_profile)) -> list[SessionInfo]:
    return await service.sessions()


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_session(
    session_id: uuid.UUID, service: ProfileService = Depends(_profile)
) -> Response:
    await service.revoke_session(session_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
