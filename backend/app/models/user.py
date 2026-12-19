"""Users, RBAC (roles/permissions) and authentication sessions."""

from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import (
    ARRAY,
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import (
    Base,
    CreatedAtMixin,
    OptionalTenantMixin,
    SoftDeleteMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
)
from app.models.enums import UserStatus, check_in


class User(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, OptionalTenantMixin, Base):
    """Any person who can sign in. Platform super admins have no organization."""

    __tablename__ = "users"
    __tenant_index__ = False  # covered by composite indexes below
    __table_args__ = (
        CheckConstraint(check_in("status", UserStatus), name="status"),
        # A platform admin has no organization; every other user has exactly one.
        CheckConstraint(
            "(is_platform_admin AND organization_id IS NULL) "
            "OR (NOT is_platform_admin AND organization_id IS NOT NULL)",
            name="platform_admin_has_no_org",
        ),
        CheckConstraint("email = lower(email)", name="email_lowercase"),
        CheckConstraint("failed_login_count >= 0", name="failed_login_count"),
        # Email is the global login identifier (unique across tenants, excluding deleted users).
        Index(
            "uq_users_email_active",
            "email",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index(
            "uq_users_org_employee_code",
            "organization_id",
            "employee_code",
            unique=True,
            postgresql_where=text("employee_code IS NOT NULL AND deleted_at IS NULL"),
        ),
        Index("ix_users_org_status", "organization_id", "status"),
        # Target of composite (organization_id, user_id) foreign keys from tenant tables.
        UniqueConstraint("organization_id", "id", name="uq_users_org_id"),
        # Branches are soft-deleted only, so no ON DELETE action is needed.
        ForeignKeyConstraint(
            ["organization_id", "branch_id"],
            ["branches.organization_id", "branches.id"],
            name="fk_users_branch_same_org",
        ),
        CheckConstraint("cardinality(languages) <= 20", name="languages_count"),
    )

    email: Mapped[str] = mapped_column(String(320))
    full_name: Mapped[str] = mapped_column(String(200))
    phone: Mapped[str | None] = mapped_column(String(32), default=None)
    employee_code: Mapped[str | None] = mapped_column(String(50), default=None)
    branch_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    # NULL until an invited user sets a password. Argon2id hash (Phase 3).
    password_hash: Mapped[str | None] = mapped_column(String(255), default=None)
    status: Mapped[str] = mapped_column(String(20), default=UserStatus.INVITED.value)
    is_platform_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    email_verified_at: Mapped[datetime | None] = mapped_column(default=None)
    last_login_at: Mapped[datetime | None] = mapped_column(default=None)
    failed_login_count: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(default=None)
    password_changed_at: Mapped[datetime | None] = mapped_column(default=None)
    # Agent profile (EMP-02). Language codes come from app.core.languages.
    languages: Mapped[list[str]] = mapped_column(
        ARRAY(String(10)), default=list, server_default=text("'{}'")
    )
    hire_date: Mapped[date | None] = mapped_column(Date, default=None)


class Permission(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """A single capability, e.g. ``calls:read``. Global reference data."""

    __tablename__ = "permissions"

    code: Mapped[str] = mapped_column(String(64), unique=True)
    description: Mapped[str] = mapped_column(String(255))
    category: Mapped[str] = mapped_column(String(32))


class Role(UUIDPrimaryKeyMixin, TimestampMixin, OptionalTenantMixin, Base):
    """A named set of permissions. System roles have ``organization_id IS NULL``."""

    __tablename__ = "roles"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "code", name="uq_roles_org_code", postgresql_nulls_not_distinct=True
        ),
        CheckConstraint("code ~ '^[a-z][a-z0-9_]{1,49}$'", name="code_format"),
        CheckConstraint("NOT is_system OR organization_id IS NULL", name="system_roles_global"),
    )

    code: Mapped[str] = mapped_column(String(50))
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str | None] = mapped_column(String(255), default=None)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)


class RolePermission(Base):
    __tablename__ = "role_permissions"

    role_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True
    )
    permission_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("permissions.id", ondelete="CASCADE"), primary_key=True, index=True
    )


class UserRole(CreatedAtMixin, OptionalTenantMixin, Base):
    __tablename__ = "user_roles"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    role_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("roles.id", ondelete="RESTRICT"), primary_key=True, index=True
    )
    granted_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )


class UserSession(UUIDPrimaryKeyMixin, TimestampMixin, OptionalTenantMixin, Base):
    """A refresh-token session. Only the SHA-256 of the token is stored.

    Rotation: each refresh creates a new row in the same ``family_id`` and marks the old one
    ``replaced_by_id``. Presenting an already-rotated token revokes the whole family (Phase 3).
    """

    __tablename__ = "user_sessions"
    __table_args__ = (
        Index(
            "ix_user_sessions_user_active", "user_id", postgresql_where=text("revoked_at IS NULL")
        ),
        Index("ix_user_sessions_family", "family_id"),
        Index("ix_user_sessions_expires_at", "expires_at"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    family_id: Mapped[uuid.UUID]
    refresh_token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime]
    last_used_at: Mapped[datetime | None] = mapped_column(default=None)
    revoked_at: Mapped[datetime | None] = mapped_column(default=None)
    revoked_reason: Mapped[str | None] = mapped_column(String(50), default=None)
    replaced_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user_sessions.id", ondelete="SET NULL"), default=None
    )
    ip_address: Mapped[str | None] = mapped_column(String(45), default=None)
    user_agent: Mapped[str | None] = mapped_column(String(500), default=None)


class PasswordResetToken(UUIDPrimaryKeyMixin, CreatedAtMixin, OptionalTenantMixin, Base):
    """Single-use, time-limited password reset / invitation token (hash stored only)."""

    __tablename__ = "password_reset_tokens"
    __table_args__ = (Index("ix_password_reset_tokens_user", "user_id"),)

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    purpose: Mapped[str] = mapped_column(String(20), default="reset")
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None] = mapped_column(default=None)
    requested_ip: Mapped[str | None] = mapped_column(String(45), default=None)
