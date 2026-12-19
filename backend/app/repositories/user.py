"""User repository (tenant-scoped)."""

from __future__ import annotations

from sqlalchemy import func, or_

from app.models import User
from app.repositories.base import Paginated, TenantRepository
from app.schemas.common import PageParams


class UserRepository(TenantRepository[User]):
    model = User

    async def get_by_email(self, email: str) -> User | None:
        result: User | None = await self.session.scalar(
            self.scoped().where(User.email == email.strip().lower())
        )
        return result

    async def get_by_employee_code(self, code: str) -> User | None:
        result: User | None = await self.session.scalar(
            self.scoped().where(User.employee_code == code)
        )
        return result

    async def search(
        self, params: PageParams, query: str | None = None, status: str | None = None
    ) -> Paginated[User]:
        filters = []
        if query:
            # Escape LIKE wildcards so user input is matched literally.
            escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = f"%{escaped.lower()}%"
            filters.append(
                or_(
                    func.lower(User.full_name).like(pattern, escape="\\"),
                    User.email.like(pattern, escape="\\"),
                    func.lower(User.employee_code).like(pattern, escape="\\"),
                )
            )
        if status:
            filters.append(User.status == status)
        return await self.list(params, *filters, order_by=(User.full_name, User.id))
