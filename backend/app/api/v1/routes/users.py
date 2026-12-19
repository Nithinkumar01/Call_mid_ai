"""Employee management endpoints."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    get_auth_service,
    get_db,
    get_dispatcher,
    get_request_meta,
    get_settings_dep,
    require,
)
from app.core.config import Settings
from app.core.permissions import P
from app.core.principal import Principal
from app.integrations.email.sender import EmailMessage
from app.models import User
from app.repositories.team import TeamRef
from app.schemas.common import Page, PageParams
from app.schemas.team import TeamSummary
from app.schemas.user import (
    UserCreateRequest,
    UserListParams,
    UserResponse,
    UserRolesRequest,
    UserUpdateRequest,
)
from app.services.audit import RequestMeta
from app.services.auth import AuthService
from app.services.users import UserService, UserWithRoles, bound_user_service
from app.workers.dispatch import TaskDispatcher

router = APIRouter(prefix="/users", tags=["users"])


def _service_for(permission: P):  # type: ignore[no-untyped-def]
    async def _dep(
        session: AsyncSession = Depends(get_db),
        settings: Settings = Depends(get_settings_dep),
        meta: RequestMeta = Depends(get_request_meta),
        principal: Principal = Depends(require(permission)),
        auth: AuthService = Depends(get_auth_service),
    ) -> UserService:
        return await bound_user_service(session, settings, meta, principal, auth)

    return _dep


reader = _service_for(P.USERS_READ)
manager = _service_for(P.USERS_MANAGE)


_COMPUTED = {"roles", "team"}


def _validate(user: User, roles: list[str], team: TeamRef | None = None) -> UserResponse:
    data = {c: getattr(user, c) for c in UserResponse.model_fields if c not in _COMPUTED}
    summary = TeamSummary(id=team.id, name=team.name) if team else None
    return UserResponse(**data, roles=roles, team=summary)


def _view(item: UserWithRoles) -> UserResponse:
    return _validate(item.user, item.roles, item.team)


@router.get("", response_model=Page[UserResponse])
async def list_users(
    page: int = Query(1, ge=1, le=100_000),
    page_size: int = Query(25, ge=1, le=100),
    filters: UserListParams = Depends(),
    service: UserService = Depends(reader),
) -> Page[UserResponse]:
    result, roles, teams = await service.list_users(
        PageParams(page=page, page_size=page_size), filters
    )
    return Page[UserResponse](
        items=[_validate(u, roles.get(u.id, []), teams.get(u.id)) for u in result.items],
        total=result.total,
        page=result.page,
        page_size=result.page_size,
    )


@router.post("", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def invite_user(
    body: UserCreateRequest,
    background: BackgroundTasks,
    service: UserService = Depends(manager),
    dispatcher: TaskDispatcher = Depends(get_dispatcher),
) -> UserResponse:
    """Create an employee and email them an invitation to set their password."""
    outbox: list[EmailMessage] = []
    created = await service.invite(body, outbox)
    for message in outbox:
        background.add_task(dispatcher.email, message)
    return _view(created)


@router.get("/{user_id}", response_model=UserResponse)
async def get_user(user_id: uuid.UUID, service: UserService = Depends(reader)) -> UserResponse:
    item = await service.get(user_id)
    return _view(item)


@router.patch("/{user_id}", response_model=UserResponse)
async def update_user(
    user_id: uuid.UUID, body: UserUpdateRequest, service: UserService = Depends(manager)
) -> UserResponse:
    item = await service.update(user_id, body)
    return _view(item)


@router.put("/{user_id}/roles", response_model=UserResponse)
async def set_user_roles(
    user_id: uuid.UUID, body: UserRolesRequest, service: UserService = Depends(manager)
) -> UserResponse:
    item = await service.set_roles(user_id, set(body.roles))
    return _view(item)


@router.post("/{user_id}/deactivate", response_model=UserResponse)
async def deactivate_user(
    user_id: uuid.UUID, service: UserService = Depends(manager)
) -> UserResponse:
    """Disable sign-in and end every session of the user. History is kept."""
    item = await service.deactivate(user_id)
    return _view(item)


@router.post("/{user_id}/reactivate", response_model=UserResponse)
async def reactivate_user(
    user_id: uuid.UUID, service: UserService = Depends(manager)
) -> UserResponse:
    item = await service.reactivate(user_id)
    return _view(item)


@router.post("/{user_id}/resend-invite", status_code=status.HTTP_204_NO_CONTENT)
async def resend_invite(
    user_id: uuid.UUID,
    background: BackgroundTasks,
    service: UserService = Depends(manager),
    dispatcher: TaskDispatcher = Depends(get_dispatcher),
) -> Response:
    outbox: list[EmailMessage] = []
    await service.resend_invite(user_id, outbox)
    for message in outbox:
        background.add_task(dispatcher.email, message)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
