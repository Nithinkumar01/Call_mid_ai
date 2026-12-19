"""Authentication endpoints. Routes only translate HTTP <-> service calls."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response, status

from app.api.deps import (
    get_auth_service,
    get_dispatcher,
    get_optional_principal,
    get_principal,
    get_settings_dep,
    require_csrf_header,
)
from app.core.config import Settings
from app.core.principal import Principal
from app.integrations.email.sender import EmailMessage
from app.schemas.auth import (
    ForgotPasswordRequest,
    LoginRequest,
    RegisterOrganizationRequest,
    ResetPasswordRequest,
    TokenResponse,
)
from app.services.auth import AuthService, IssuedTokens
from app.workers.dispatch import TaskDispatcher

router = APIRouter(prefix="/auth", tags=["auth"])


def _cookie_path(settings: Settings) -> str:
    return f"{settings.api_v1_prefix}/auth"


def _token_response(tokens: IssuedTokens, response: Response, settings: Settings) -> TokenResponse:
    response.set_cookie(
        key=settings.refresh_cookie_name,
        value=tokens.refresh_token,
        max_age=int((tokens.refresh_expires_at - datetime.now(UTC)).total_seconds()),
        path=_cookie_path(settings),
        httponly=True,
        secure=settings.secure_cookies,
        samesite="strict",
    )
    return TokenResponse(
        access_token=tokens.access_token,
        expires_in=int((tokens.access_expires_at - datetime.now(UTC)).total_seconds()),
    )


def _clear_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        key=settings.refresh_cookie_name,
        path=_cookie_path(settings),
        httponly=True,
        secure=settings.secure_cookies,
        samesite="strict",
    )


def _send_after_commit(
    background: BackgroundTasks, dispatcher: TaskDispatcher, outbox: list[EmailMessage]
) -> None:
    for message in outbox:
        background.add_task(dispatcher.email, message)


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
async def register(
    body: RegisterOrganizationRequest,
    response: Response,
    service: AuthService = Depends(get_auth_service),
    settings: Settings = Depends(get_settings_dep),
) -> TokenResponse:
    """Create an organization (14-day trial) and its first Organization Admin."""
    return _token_response(await service.register_organization(body), response, settings)


@router.post("/login", response_model=TokenResponse)
async def login(
    body: LoginRequest,
    response: Response,
    service: AuthService = Depends(get_auth_service),
    settings: Settings = Depends(get_settings_dep),
) -> TokenResponse:
    return _token_response(await service.login(body), response, settings)


@router.post("/refresh", response_model=TokenResponse, dependencies=[Depends(require_csrf_header)])
async def refresh(
    request: Request,
    response: Response,
    service: AuthService = Depends(get_auth_service),
    settings: Settings = Depends(get_settings_dep),
) -> TokenResponse:
    """Exchange the refresh cookie for a new access token (the cookie is rotated)."""
    token = request.cookies.get(settings.refresh_cookie_name)
    try:
        tokens = await service.refresh(token)
    except Exception:
        _clear_cookie(response, settings)
        raise
    return _token_response(tokens, response, settings)


@router.post(
    "/logout", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(require_csrf_header)]
)
async def logout(
    request: Request,
    service: AuthService = Depends(get_auth_service),
    settings: Settings = Depends(get_settings_dep),
    principal: Principal | None = Depends(get_optional_principal),
) -> Response:
    await service.logout(request.cookies.get(settings.refresh_cookie_name), principal)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    _clear_cookie(response, settings)
    return response


@router.post("/logout-all", status_code=status.HTTP_204_NO_CONTENT)
async def logout_all(
    service: AuthService = Depends(get_auth_service),
    settings: Settings = Depends(get_settings_dep),
    principal: Principal = Depends(get_principal),
) -> Response:
    """Sign out of every device."""
    await service.logout_all(principal)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    _clear_cookie(response, settings)
    return response


@router.post("/password/forgot", status_code=status.HTTP_202_ACCEPTED)
async def forgot_password(
    body: ForgotPasswordRequest,
    background: BackgroundTasks,
    service: AuthService = Depends(get_auth_service),
    dispatcher: TaskDispatcher = Depends(get_dispatcher),
) -> dict[str, str]:
    """Always returns 202, whether or not the email is registered."""
    outbox: list[EmailMessage] = []
    await service.forgot_password(body.email, outbox)
    _send_after_commit(background, dispatcher, outbox)
    return {"message": "If an account exists for this email, a reset link has been sent."}


@router.post("/password/reset", status_code=status.HTTP_204_NO_CONTENT)
async def reset_password(
    body: ResetPasswordRequest,
    service: AuthService = Depends(get_auth_service),
) -> Response:
    """Set a new password with a reset or invitation token. Signs out every session."""
    await service.reset_password(body.token, body.new_password)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
