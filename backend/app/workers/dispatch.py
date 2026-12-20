"""Handing work to the background workers.

The API never runs slow work in the request. After a transaction commits it *dispatches*:

* ``CeleryDispatcher`` publishes a Celery message to Redis; a worker picks it up.
* ``InlineDispatcher`` runs the same code in the API process after the response. It exists for
  tests and single-process development; settings refuse it outside development.

Failure handling when the broker is unreachable:

* an email is sent directly from the API instead, so password resets and invitations aren't
  lost during a Redis outage;
* a processing job stays ``pending`` in the database, and the maintenance sweep dispatches it
  again (see ``app.services.maintenance``), so no job is lost either.

Messages carry only identifiers, never audio or call content. Email messages do carry the email
body (including one-time links), which is why the broker must stay on a private network.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from typing import Any, Protocol

from celery import Celery

from app.integrations.email.sender import EmailMessage, EmailSender, send_safely
from app.models.enums import JobKind

logger = logging.getLogger(__name__)

EMAIL_TASK = "callmind.email.send"
JOB_TASK = "callmind.jobs.run"
QUEUE_FOR_KIND: dict[str, str] = {  # PIPE-05: separate queues per kind of work
    JobKind.VALIDATE_RECORDING.value: "default",
    JobKind.TRANSCRIBE_CALL.value: "stt",
    JobKind.ANALYZE_CALL.value: "llm",
    JobKind.EVALUATE_CALL.value: "llm",
}
_PUBLISH_RETRY = {"max_retries": 2, "interval_start": 0, "interval_step": 0.5, "interval_max": 1}


@dataclass(frozen=True, slots=True)
class JobRef:
    job_id: uuid.UUID
    organization_id: uuid.UUID
    kind: str


class TaskDispatcher(Protocol):
    async def email(self, message: EmailMessage) -> None: ...

    async def job(self, ref: JobRef) -> None: ...


def producer(broker_url: str) -> Celery:
    """A publish-only Celery app: the API sends tasks by name and never imports worker code.

    Note: Celery gives the ``CELERY_BROKER_URL`` environment variable precedence over
    ``broker_url``. Our setting reads the same variable, so both always agree.
    """
    app = Celery("callmind-api", broker=broker_url)
    app.conf.update(
        task_serializer="json",
        accept_content=["json"],
        broker_connection_timeout=2,
        broker_connection_retry_on_startup=False,
        task_ignore_result=True,
    )
    return app


class CeleryDispatcher:
    def __init__(self, app: Celery, email_fallback: EmailSender) -> None:
        self._app = app
        self._fallback = email_fallback

    def _publish(self, name: str, args: list[Any], queue: str) -> None:
        self._app.send_task(name, args=args, queue=queue, retry=True, retry_policy=_PUBLISH_RETRY)

    async def email(self, message: EmailMessage) -> None:
        try:
            await asyncio.to_thread(self._publish, EMAIL_TASK, [asdict(message)], "default")
        except Exception as exc:  # broker down: don't lose the email
            logger.warning("email_dispatch_failed_sending_directly", extra={"error": repr(exc)})
            await send_safely(self._fallback, message)

    async def job(self, ref: JobRef) -> None:
        queue = QUEUE_FOR_KIND.get(ref.kind, "default")
        try:
            await asyncio.to_thread(
                self._publish, JOB_TASK, [str(ref.job_id), str(ref.organization_id)], queue
            )
        except Exception as exc:  # the maintenance sweep dispatches pending jobs again
            logger.warning(
                "job_dispatch_failed",
                extra={"job_id": str(ref.job_id), "kind": ref.kind, "error": repr(exc)},
            )


class InlineDispatcher:
    def __init__(self, sender: EmailSender, run_job: Callable[[JobRef], Awaitable[object]]) -> None:
        self._sender = sender
        self._run_job = run_job

    async def email(self, message: EmailMessage) -> None:
        await send_safely(self._sender, message)

    async def job(self, ref: JobRef) -> None:
        try:
            await self._run_job(ref)
        except Exception:  # same contract as a worker: never break the caller
            logger.exception("inline_job_failed", extra={"job_id": str(ref.job_id)})
