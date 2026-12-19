"""Database engine and session factory (SQLAlchemy 2.x, asyncpg).

The runtime engine connects with the least-privilege app role, for which PostgreSQL Row-Level
Security is always enforced. Tenant context is applied per transaction (see ``app.core.tenancy``).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.core.config import Settings


def create_engine(
    settings: Settings, *, migration: bool = False, worker: bool = False
) -> AsyncEngine:
    """The runtime engine. ``worker=True`` disables pooling: each Celery task runs its own event
    loop, and asyncpg connections can't be shared between loops."""
    url = settings.migration_database_url if migration else settings.database_url
    pool: dict[str, Any] = (
        {"poolclass": NullPool}
        if worker
        else {
            "pool_size": settings.db_pool_size,
            "max_overflow": settings.db_max_overflow,
            "pool_timeout": settings.db_pool_timeout_seconds,
            "pool_pre_ping": True,
            "pool_recycle": 1800,
        }
    )
    return create_async_engine(
        url,
        **pool,
        connect_args={
            "server_settings": {
                "application_name": "callmind-worker" if worker else "callmind-api",
                "statement_timeout": str(settings.db_statement_timeout_ms),
                "idle_in_transaction_session_timeout": "60000",
            },
            "timeout": 5,
        },
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False, autoflush=False)


async def check_database(engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))
