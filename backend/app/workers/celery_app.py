"""The Celery application run by workers.

Start a worker (and, in development, the scheduler in the same process):

    celery -A app.workers.celery_app worker -Q default,stt,llm -B --concurrency 1

Reliability settings:

* ``acks_late`` + ``reject_on_worker_lost``: a task is acknowledged only after it finishes, so a
  crashed worker doesn't lose it.
* ``prefetch_multiplier=1``: a worker doesn't hoard messages it can't start yet.
* Results are not stored: job state lives in ``processing_jobs``.
* The visibility timeout is longer than the longest task, so Redis doesn't redeliver a task
  that is still running.
"""

from __future__ import annotations

from typing import Any

from celery import Celery
from celery.signals import setup_logging
from kombu.entity import Queue

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging

QUEUES = ("default", "stt", "llm")


def create_celery(settings: Settings) -> Celery:
    app = Celery("callmind", broker=settings.celery_broker_url, include=["app.workers.tasks"])
    app.conf.update(
        task_default_queue="default",
        task_queues=tuple(Queue(name) for name in QUEUES),
        task_serializer="json",
        accept_content=["json"],
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,
        task_ignore_result=True,
        task_time_limit=60 * 60,
        task_soft_time_limit=55 * 60,
        broker_connection_retry_on_startup=True,
        broker_transport_options={"visibility_timeout": 2 * 60 * 60},
        worker_hijack_root_logger=False,
        worker_max_tasks_per_child=200,  # bounds memory growth on a small machine
        enable_utc=True,
        timezone="UTC",
        beat_schedule={
            "dispatch-pending-jobs": {
                "task": "callmind.maintenance.dispatch_pending_jobs",
                "schedule": 5 * 60,
            },
            "expire-abandoned-uploads": {
                "task": "callmind.maintenance.expire_abandoned_uploads",
                "schedule": 15 * 60,
            },
            "queue-waiting-calls": {
                "task": "callmind.maintenance.queue_waiting_calls",
                "schedule": 10 * 60,
            },
            "queue-waiting-analyses": {
                "task": "callmind.maintenance.queue_waiting_analyses",
                "schedule": 10 * 60,
            },
            "queue-waiting-evaluations": {
                "task": "callmind.maintenance.queue_waiting_evaluations",
                "schedule": 10 * 60,
            },
            "deliver-notification-emails": {
                "task": "callmind.maintenance.deliver_notification_emails",
                "schedule": 60,
            },
            "check-plan-usage": {
                "task": "callmind.maintenance.check_plan_usage",
                "schedule": 60 * 60,
            },
            "check-trials": {
                "task": "callmind.maintenance.check_trials",
                "schedule": 6 * 60 * 60,
            },
            "apply-retention": {
                "task": "callmind.maintenance.apply_retention",
                "schedule": 60 * 60,
            },
            "cleanup-sessions": {
                "task": "callmind.maintenance.cleanup_sessions",
                "schedule": 24 * 60 * 60,
            },
        },
    )
    return app


@setup_logging.connect
def _logging(**_: Any) -> None:
    settings = get_settings()
    configure_logging(settings.log_level, json_logs=settings.log_json)


celery_app = create_celery(get_settings())
