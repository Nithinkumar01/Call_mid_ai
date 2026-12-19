"""Repository base classes — the only place that builds database queries.

* :class:`TenantRepository` is used for every tenant-owned model. It requires an organization
  context and adds ``organization_id = :org`` to every query, independently of the RLS policy.
  There is deliberately no un-scoped method on it.
* :class:`GlobalRepository` is for global reference data (plans, permissions).
* Soft-deleted rows are excluded by default.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, ClassVar

from sqlalchemy import ColumnElement, Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from app.core.tenancy import TenantContext, TenantContextError, get_tenant
from app.models.base import Base
from app.schemas.common import PageParams


def escape_like(text: str) -> str:
    r"""Escape LIKE/ILIKE wildcards (use with ``escape="\\"``) so input matches literally."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@dataclass(frozen=True, slots=True)
class Paginated[T]:
    """One page of ORM rows. API routes convert it to the ``Page[Schema]`` response model."""

    items: list[T]
    total: int
    page: int
    page_size: int

    @property
    def pages(self) -> int:
        return (self.total + self.page_size - 1) // self.page_size if self.total else 0


class _RepositoryBase[M: Base]:
    model: ClassVar[type[Base]]

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def _model(self) -> type[M]:
        return self.model  # type: ignore[return-value]

    def _base_select(self, *, include_deleted: bool = False) -> Select[M]:
        model = self._model()
        stmt = select(model)
        deleted_at = getattr(model, "deleted_at", None)
        if deleted_at is not None and not include_deleted:
            stmt = stmt.where(deleted_at.is_(None))
        return stmt

    async def _paginate(
        self,
        stmt: Select[M],
        params: PageParams,
        order_by: Sequence[ColumnElement[Any] | InstrumentedAttribute[Any]],
    ) -> Paginated[M]:
        total = await self.session.scalar(select(func.count()).select_from(stmt.subquery()))
        rows = await self.session.scalars(
            stmt.order_by(*order_by).offset(params.offset).limit(params.page_size)
        )
        return Paginated(
            items=list(rows), total=int(total or 0), page=params.page, page_size=params.page_size
        )


class TenantRepository[M: Base](_RepositoryBase[M]):
    """CRUD for a tenant-owned model, always scoped to the session's organization."""

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)
        ctx = get_tenant(session)
        if ctx is None or ctx.organization_id is None:
            raise TenantContextError(
                f"{type(self).__name__} requires a session bound to an organization"
            )
        self.ctx: TenantContext = ctx
        self.organization_id: uuid.UUID = ctx.organization_id
        if not hasattr(self.model, "organization_id"):
            raise TypeError(f"{self.model.__name__} is not a tenant-owned model")

    def _org_column(self) -> InstrumentedAttribute[uuid.UUID]:
        return self.model.organization_id  # type: ignore[attr-defined, no-any-return]

    def scoped(self, *, include_deleted: bool = False) -> Select[M]:
        """A SELECT already filtered to this organization (and to non-deleted rows)."""
        return self._base_select(include_deleted=include_deleted).where(
            self._org_column() == self.organization_id
        )

    async def get(self, id_: uuid.UUID, *, include_deleted: bool = False) -> M | None:
        stmt = self.scoped(include_deleted=include_deleted).where(
            self.model.id == id_  # type: ignore[attr-defined]
        )
        result: M | None = await self.session.scalar(stmt)
        return result

    async def list(
        self,
        params: PageParams,
        *filters: ColumnElement[bool],
        order_by: Sequence[ColumnElement[Any] | InstrumentedAttribute[Any]] = (),
    ) -> Paginated[M]:
        stmt = self.scoped().where(*filters)
        default_order = (self.model.id,)  # type: ignore[attr-defined]  # uuid7 ≈ creation order
        return await self._paginate(stmt, params, order_by or default_order)

    async def count(self, *filters: ColumnElement[bool]) -> int:
        stmt = select(func.count()).select_from(self.scoped().where(*filters).subquery())
        return int(await self.session.scalar(stmt) or 0)

    async def add(self, obj: M) -> M:
        current = getattr(obj, "organization_id", None)
        if current is not None and current != self.organization_id:
            raise TenantContextError("cannot create a record in another organization")
        obj.organization_id = self.organization_id  # type: ignore[attr-defined]
        self.session.add(obj)
        await self.session.flush()
        return obj


class GlobalRepository[M: Base](_RepositoryBase[M]):
    """Read access to global (non-tenant) reference tables."""

    async def get(self, id_: uuid.UUID) -> M | None:
        stmt = self._base_select().where(self.model.id == id_)  # type: ignore[attr-defined]
        result: M | None = await self.session.scalar(stmt)
        return result

    async def get_by(self, **values: Any) -> M | None:
        result: M | None = await self.session.scalar(self._base_select().filter_by(**values))
        return result

    async def all(self) -> list[M]:
        return list(await self.session.scalars(self._base_select()))
