"""Shared test configuration.

Tests run against the real docker-compose services (PostgreSQL, Redis, S3-compatible storage),
using a dedicated test database (``TEST_DB_NAME``) and Redis DB 15 so development data is untouched.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient

# Must happen before any app module reads settings.
os.environ["ENVIRONMENT"] = "test"
os.environ["DB_NAME"] = os.environ.get("TEST_DB_NAME", "callmind_test")
os.environ["REDIS_URL"] = os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15")
os.environ.setdefault("LOG_JSON", "true")
os.environ["CORS_ORIGINS"] = "http://localhost:5173"
# Cheaper Argon2 parameters keep the suite fast; production parameters are unaffected.
os.environ["ARGON2_MEMORY_KIB"] = "8192"
os.environ["ARGON2_TIME_COST"] = "1"
os.environ["SMTP_HOST"] = os.environ.get("TEST_SMTP_HOST", "localhost")
os.environ["SMTP_PORT"] = os.environ.get("TEST_SMTP_PORT", "1025")
# Recordings go to a separate bucket; jobs run in-process unless a test uses a real worker.
os.environ["S3_BUCKET_RECORDINGS"] = os.environ.get("TEST_S3_BUCKET", "callmind-test-recordings")
os.environ["TASK_DISPATCH"] = "inline"
os.environ["CELERY_BROKER_URL"] = os.environ.get(
    "TEST_CELERY_BROKER_URL", "redis://localhost:6379/14"
)

from fastapi import FastAPI

from app.core.config import Settings, get_settings
from app.main import create_app

pytest_plugins = ["tests.fixtures.database"]


@pytest.fixture(scope="session")
def settings() -> Settings:
    get_settings.cache_clear()
    s = get_settings()
    assert s.db_name.endswith("_test"), "refusing to run tests against a non-test database"
    return s


@pytest.fixture
async def app(settings: Settings) -> AsyncIterator[FastAPI]:
    application = create_app(settings)
    async with application.router.lifespan_context(application):
        yield application


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://testserver") as c:
        yield c
