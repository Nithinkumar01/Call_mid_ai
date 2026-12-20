"""In-app notifications (Module 12: NOT-01). Everyone sees only their own."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy import ColumnElement, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, get_principal
from app.core.errors import NotFoundError, PermissionDeniedError
from app.core.permissions import P
from app.core.principal import Principal
from app.models import Notification
from app.schemas.notification import NotificationItem, NotificationPage, UnreadCount

router = APIRouter(prefix="/notifications", tags=["notifications"])


def _mine(principal: Principal = Depends(get_principal)) -> Principal:
    if not principal.has(P.NOTIFICATIONS_READ) or principal.organization_id is None:
        raise PermissionDeniedError()
    return principal


def _own(principal: Principal) -> list[ColumnElement[bool]]:
    return [
        Notification.organization_id == principal.organization_id,
        Notification.user_id == principal.user_id,
    ]


@router.get("", response_model=NotificationPage)
async def list_notifications(
    unread_only: bool = False,
    page: int = Query(1, ge=1, le=10_000),
    page_size: int = Query(20, ge=1, le=100),
    session: AsyncSession = Depends(get_db),
    principal: Principal = Depends(_mine),
) -> NotificationPage:
    own = _own(principal)
    stmt = select(Notification).where(*own)
    if unread_only:
        stmt = stmt.where(Notification.read_at.is_(None))
    total = await session.scalar(select(func.count()).select_from(stmt.subquery()))
    unread = await session.scalar(
        select(func.count()).select_from(Notification).where(*own, Notification.read_at.is_(None))
    )
    rows = await session.scalars(
        stmt.order_by(Notification.created_at.desc(), Notification.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return NotificationPage(
        items=[NotificationItem.model_validate(n) for n in rows],
        total=int(total or 0),
        unread=int(unread or 0),
        page=page,
        page_size=page_size,
    )


@router.get("/unread-count", response_model=UnreadCount)
async def unread_count(
    session: AsyncSession = Depends(get_db), principal: Principal = Depends(_mine)
) -> UnreadCount:
    n = await session.scalar(
        select(func.count())
        .select_from(Notification)
        .where(*_own(principal), Notification.read_at.is_(None))
    )
    return UnreadCount(unread=int(n or 0))


@router.post("/{notification_id}/read", response_model=NotificationItem)
async def mark_read(
    notification_id: uuid.UUID,
    session: AsyncSession = Depends(get_db),
    principal: Principal = Depends(_mine),
) -> NotificationItem:
    notification = await session.scalar(
        select(Notification).where(*_own(principal), Notification.id == notification_id)
    )
    if notification is None:
        raise NotFoundError("Notification not found.")
    if notification.read_at is None:
        notification.read_at = datetime.now(UTC)
        await session.commit()
    return NotificationItem.model_validate(notification)


@router.post("/read-all", status_code=status.HTTP_204_NO_CONTENT)
async def mark_all_read(
    session: AsyncSession = Depends(get_db), principal: Principal = Depends(_mine)
) -> Response:
    await session.execute(
        update(Notification)
        .where(*_own(principal), Notification.read_at.is_(None))
        .values(read_at=datetime.now(UTC))
    )
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
