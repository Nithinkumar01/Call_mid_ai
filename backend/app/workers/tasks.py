"""Celery tasks: thin wrappers around the services that do the work.

Each task runs its async service code with ``asyncio.run`` and an engine without a pool
(see ``create_engine(worker=True)``), so nothing is shared between tasks' event loops.
"""

from __future__ import annotations

import asyncio
import logging
import smtplib
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from celery import Task

from app.core.config import Settings, get_settings
from app.core.database import create_engine, create_session_factory
from app.integrations.email.sender import EmailMessage, SmtpEmailSender
from app.integrations.storage.s3 import S3ObjectStorage
from app.services import maintenance
from app.services.processing import JobContext, run_job
from app.workers.celery_app import celery_app
from app.workers.dispatch import (
    EMAIL_TASK,
    JOB_TASK,
    CeleryDispatcher,
    JobRef,
    producer,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _Runtime:
    settings: Settings
    job: JobContext
    maintenance: maintenance.MaintenanceContext


@asynccontextmanager
async def _runtime() -> AsyncIterator[_Runtime]:
    settings = get_settings()
    engine = create_engine(settings, worker=True)
    try:
        factory = create_session_factory(engine)
        storage = S3ObjectStorage.from_settings(settings)
        dispatcher = CeleryDispatcher(
            producer(settings.celery_broker_url), SmtpEmailSender(settings)
        )
        yield _Runtime(
            settings,
            JobContext(factory, storage, settings, dispatcher),
            maintenance.MaintenanceContext(factory, storage, settings, dispatcher),
        )
    finally:
        await engine.dispose()


# --- Email (moved from FastAPI background tasks in Phase 5) ---------------------------------


@celery_app.task(
    name=EMAIL_TASK,
    autoretry_for=(smtplib.SMTPException, OSError),
    retry_backoff=30,
    retry_backoff_max=600,
    retry_jitter=True,
    max_retries=5,
)
def send_email(message: dict[str, Any]) -> None:
    email = EmailMessage(**message)
    settings = get_settings()
    if not settings.email_enabled:
        logger.info("email_disabled", extra={"subject": email.subject})
        return
    SmtpEmailSender(settings)._send_sync(email)
    logger.info("email_sent", extra={"to_domain": email.to.rsplit("@", 1)[-1]})


# --- Processing jobs ------------------------------------------------------------------------


@celery_app.task(name=JOB_TASK, bind=True, max_retries=None)
def run_processing_job(self: Task, job_id: str, organization_id: str) -> str:
    async def _go() -> tuple[str, float | None]:
        async with _runtime() as rt:
            ref = JobRef(uuid.UUID(job_id), uuid.UUID(organization_id), kind="")
            outcome = await run_job(ref, rt.job)
            return outcome.status, outcome.retry_after

    status, retry_after = asyncio.run(_go())
    if retry_after is not None:
        # The job row already counts the attempt; the database decides when to stop.
        raise self.retry(countdown=retry_after)
    return status


# --- Maintenance (Celery beat) -------------------------------------------------------------


def _maintenance(
    work: Callable[[maintenance.MaintenanceContext], Awaitable[dict[str, int]]],
) -> dict[str, int]:
    async def _go() -> dict[str, int]:
        async with _runtime() as rt:
            return await work(rt.maintenance)

    return asyncio.run(_go())


@celery_app.task(name="callmind.maintenance.dispatch_pending_jobs")
def dispatch_pending_jobs() -> dict[str, int]:
    return _maintenance(maintenance.dispatch_pending_jobs)


@celery_app.task(name="callmind.maintenance.expire_abandoned_uploads")
def expire_abandoned_uploads() -> dict[str, int]:
    return _maintenance(maintenance.expire_abandoned_uploads)


@celery_app.task(name="callmind.maintenance.queue_waiting_calls")
def queue_waiting_calls() -> dict[str, int]:
    return _maintenance(maintenance.queue_waiting_calls)


@celery_app.task(name="callmind.maintenance.queue_waiting_analyses")
def queue_waiting_analyses() -> dict[str, int]:
    return _maintenance(maintenance.queue_waiting_analyses)


@celery_app.task(name="callmind.maintenance.queue_waiting_evaluations")
def queue_waiting_evaluations() -> dict[str, int]:
    return _maintenance(maintenance.queue_waiting_evaluations)


@celery_app.task(name="callmind.maintenance.deliver_notification_emails")
def deliver_notification_emails() -> dict[str, int]:
    return _maintenance(maintenance.deliver_notification_emails)


@celery_app.task(name="callmind.maintenance.check_plan_usage")
def check_plan_usage() -> dict[str, int]:
    return _maintenance(maintenance.check_plan_usage)


@celery_app.task(name="callmind.maintenance.check_trials")
def check_trials() -> dict[str, int]:
    return _maintenance(maintenance.check_trials)


@celery_app.task(name="callmind.maintenance.apply_retention")
def apply_retention() -> dict[str, int]:
    return _maintenance(maintenance.apply_retention)


@celery_app.task(name="callmind.maintenance.cleanup_sessions")
def cleanup_sessions() -> dict[str, int]:
    return _maintenance(maintenance.cleanup_sessions)
