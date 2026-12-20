"""FastAPI application factory."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import health
from app.api.v1.router import api_router
from app.core.config import Settings, get_settings
from app.core.database import check_database, create_engine, create_session_factory
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging
from app.core.rate_limit import RateLimiter
from app.core.redis import check_redis, create_redis
from app.integrations.email.sender import SmtpEmailSender
from app.integrations.storage.s3 import S3ObjectStorage
from app.middleware.request_context import REQUEST_ID_HEADER, RequestContextMiddleware
from app.middleware.security_headers import SecurityHeadersMiddleware
from app.workers.dispatch import (
    CeleryDispatcher,
    InlineDispatcher,
    JobRef,
    TaskDispatcher,
    producer,
)

logger = logging.getLogger(__name__)


def _dispatcher(settings: Settings, app: FastAPI, sender: SmtpEmailSender) -> TaskDispatcher:
    if settings.task_dispatch == "inline":
        # Tests and single-process development: run jobs in this process after the response.
        from app.services.processing import JobContext, run_job

        def _context() -> JobContext:
            return JobContext(
                app.state.db_session_factory, app.state.storage, settings, app.state.dispatcher
            )

        async def _run(ref: JobRef) -> object:
            return await run_job(ref, _context())

        return InlineDispatcher(sender, _run)
    return CeleryDispatcher(producer(settings.celery_broker_url), sender)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    # Creating clients does not connect; an unavailable dependency shows up in /health/ready
    # instead of preventing startup.
    engine = create_engine(settings)
    redis = create_redis(settings)
    storage = S3ObjectStorage.from_settings(settings)

    app.state.db_engine = engine
    app.state.db_session_factory = create_session_factory(engine)
    app.state.redis = redis
    app.state.storage = storage
    app.state.rate_limiter = RateLimiter(redis, enabled=settings.rate_limit_enabled)
    sender = SmtpEmailSender(settings)
    app.state.email_sender = sender
    app.state.dispatcher = _dispatcher(settings, app, sender)
    app.state.health_checks = {
        "database": partial(check_database, engine),
        "redis": partial(check_redis, redis),
        "storage": storage.check,
    }
    logger.info("startup", extra={"environment": settings.environment})
    try:
        yield
    finally:
        await redis.aclose()
        await engine.dispose()
        logger.info("shutdown")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, json_logs=settings.log_json)

    app = FastAPI(
        title=f"{settings.app_name} API",
        version=settings.app_version,
        lifespan=lifespan,
        docs_url="/api/docs" if settings.show_docs else None,
        redoc_url="/api/redoc" if settings.show_docs else None,
        openapi_url="/api/openapi.json" if settings.show_docs else None,
    )
    app.state.settings = settings

    register_exception_handlers(app)

    # Middleware: the last added runs first (outermost).
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            REQUEST_ID_HEADER,
            "Idempotency-Key",
            "X-CallMind-CSRF",
        ],
        expose_headers=[REQUEST_ID_HEADER],
        max_age=600,
    )
    app.add_middleware(SecurityHeadersMiddleware, hsts=settings.is_production)
    app.add_middleware(RequestContextMiddleware)

    app.include_router(health.router)
    app.include_router(api_router, prefix=settings.api_v1_prefix)
    return app
