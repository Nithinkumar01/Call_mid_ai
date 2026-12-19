"""Declarative base and reusable column mixins.

Conventions:
* UUIDv7 primary keys (time-ordered, unguessable).
* ``created_at`` / ``updated_at`` are ``timestamptz`` maintained by the database.
* Tenant-owned tables use :class:`TenantMixin`; every such table is protected by a PostgreSQL
  Row-Level Security policy (see the ``rls`` migration and ``tests/db/test_rls_coverage.py``).
* Enumerations are stored as ``varchar`` + CHECK constraints (simpler migrations than PG enums).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, MetaData, Uuid, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, declared_attr, mapped_column

from app.utils.ids import uuid7

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    type_annotation_map = {
        datetime: DateTime(timezone=True),
        uuid.UUID: Uuid(as_uuid=True),
        dict[str, Any]: JSONB,
    }


class UUIDPrimaryKeyMixin:
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)


class CreatedAtMixin:
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class TimestampMixin(CreatedAtMixin):
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class SoftDeleteMixin:
    deleted_at: Mapped[datetime | None] = mapped_column(default=None)

    @property
    def is_deleted(self) -> bool:
        return self.deleted_at is not None


class TenantMixin:
    """Row belongs to exactly one organization (NOT NULL).

    A single-column index on ``organization_id`` is created unless the table sets
    ``__tenant_index__ = False`` because a composite index already starts with that column.
    """

    __tenant_index__: bool = True

    @declared_attr
    def organization_id(cls) -> Mapped[uuid.UUID]:
        return mapped_column(
            ForeignKey("organizations.id", ondelete="RESTRICT"),
            index=cls.__tenant_index__,
            nullable=False,
        )


class OptionalTenantMixin:
    """Row belongs to one organization, or to the platform itself when NULL (platform admins)."""

    __tenant_index__: bool = True

    @declared_attr
    def organization_id(cls) -> Mapped[uuid.UUID | None]:
        return mapped_column(
            ForeignKey("organizations.id", ondelete="RESTRICT"),
            index=cls.__tenant_index__,
            nullable=True,
        )
