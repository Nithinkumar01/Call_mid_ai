"""Migrations: reversible, and in sync with the ORM models."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.fixtures.database import run_alembic


async def _public_tables(engine: AsyncEngine) -> set[str]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        )
        return {r[0] for r in rows}


async def test_full_downgrade_then_upgrade_roundtrip(owner_engine: AsyncEngine) -> None:
    down = run_alembic("downgrade", "base")
    assert down.returncode == 0, down.stderr
    assert await _public_tables(owner_engine) == {"alembic_version"}

    async with owner_engine.connect() as conn:
        functions = await conn.scalar(
            text("SELECT count(*) FROM pg_proc WHERE proname LIKE 'app\\_%' ESCAPE '\\'")
        )
    assert functions == 0, "RLS helper functions must be dropped on downgrade"

    up = run_alembic("upgrade", "head")
    assert up.returncode == 0, up.stderr
    assert "organizations" in await _public_tables(owner_engine)


def test_models_and_migrations_have_no_drift() -> None:
    result = run_alembic("check")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "No new upgrade operations detected" in result.stdout + result.stderr
