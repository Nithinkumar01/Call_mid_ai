"""Shared database fixtures (loaded for every test package via ``pytest_plugins``).

* ``owner_engine``  — schema owner (BYPASSRLS). Used only to arrange test data and clean up.
* ``app_engine``    — the real runtime role (NOBYPASSRLS). Every isolation assertion uses this.

Migrations are applied once per session with the real ``alembic`` CLI.
"""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator, Callable, Coroutine
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.core.config import Settings
from app.models import Branch, Organization, User
from app.models.enums import UserStatus

BACKEND_DIR = Path(__file__).resolve().parents[2]

# Delete order respects foreign keys; system roles / permissions / plans are kept.
_CLEANUP = (
    "DELETE FROM notifications",
    "DELETE FROM usage_records",
    "DELETE FROM audit_logs",
    "DELETE FROM platform_settings",
    "DELETE FROM processing_jobs",
    "DELETE FROM evaluation_corrections",
    "DELETE FROM evaluation_scores",
    "DELETE FROM evaluations",
    "DELETE FROM qa_template_versions",
    "DELETE FROM qa_templates",
    "DELETE FROM ai_insights",
    "DELETE FROM transcripts",
    "DELETE FROM recordings",
    "DELETE FROM calls",
    "DELETE FROM password_reset_tokens",
    "DELETE FROM user_sessions",
    "DELETE FROM user_roles",
    "DELETE FROM team_memberships",
    "DELETE FROM teams",
    "DELETE FROM users",
    "DELETE FROM roles WHERE organization_id IS NOT NULL",
    "DELETE FROM branches",
    "DELETE FROM subscriptions",
    "DELETE FROM organizations",
)


def run_alembic(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND_DIR,
        env=os.environ.copy(),
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture(scope="session")
def migrated_database(settings: Settings) -> None:
    result = run_alembic("upgrade", "head")
    assert result.returncode == 0, result.stderr


@pytest.fixture
async def owner_engine(settings: Settings) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    yield engine
    await engine.dispose()


@pytest.fixture
async def app_engine(settings: Settings) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    yield engine
    await engine.dispose()


@pytest.fixture
def app_sessions(app_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(app_engine, expire_on_commit=False)


@pytest.fixture
def owner_sessions(owner_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(owner_engine, expire_on_commit=False)


@pytest.fixture
async def clean_tables(settings: Settings) -> AsyncIterator[None]:
    """Remove all tenant data before and after the test (reference data is kept). Cleaning
    first too means an interrupted earlier run can't leak data into this one."""

    async def _clean() -> None:
        engine = create_async_engine(settings.migration_database_url, poolclass=NullPool)
        async with engine.begin() as conn:
            for statement in _CLEANUP:
                await conn.execute(text(statement))
        await engine.dispose()

    await _clean()
    yield
    await _clean()


# --- Data builders (run as owner, bypassing RLS, to arrange scenarios) -------------------------

Factory = Callable[..., Coroutine[Any, Any, Any]]


@pytest.fixture
def make_org(owner_sessions: async_sessionmaker[AsyncSession]) -> Factory:
    async def _make(name: str = "Acme BPO", **values: Any) -> Organization:
        slug = values.pop("slug", f"{name.lower().replace(' ', '-')}-{uuid.uuid4().hex[:6]}")
        async with owner_sessions() as s, s.begin():
            org = Organization(name=name, slug=slug, **values)
            s.add(org)
        return org

    return _make


@pytest.fixture
def make_user(owner_sessions: async_sessionmaker[AsyncSession]) -> Factory:
    async def _make(org: Organization | None, email: str | None = None, **values: Any) -> User:
        async with owner_sessions() as s, s.begin():
            user = User(
                organization_id=org.id if org else None,
                is_platform_admin=org is None,
                email=email or f"user-{uuid.uuid4().hex[:8]}@example.test",
                full_name=values.pop("full_name", "Test User"),
                status=values.pop("status", UserStatus.ACTIVE.value),
                **values,
            )
            s.add(user)
        return user

    return _make


@pytest.fixture
def make_branch(owner_sessions: async_sessionmaker[AsyncSession]) -> Factory:
    async def _make(org: Organization, code: str = "HYD", **values: Any) -> Branch:
        async with owner_sessions() as s, s.begin():
            branch = Branch(
                organization_id=org.id, code=code, name=values.pop("name", code), **values
            )
            s.add(branch)
        return branch

    return _make
