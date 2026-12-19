"""Background jobs and scheduled maintenance, against the real database, storage and broker.

The API's dispatcher is replaced by one that only records jobs, so each test decides when (and
with which storage) the worker code runs.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from app.integrations.email.sender import EmailMessage
from app.integrations.storage.s3 import S3ObjectStorage
from app.services import maintenance
from app.services.processing import JobContext, run_job
from app.workers.dispatch import JobRef
from tests.api.conftest import (
    API,
    Account,
    Mailpit,
    invite_member,
    put_file,
    register,
    upload_body,
)
from tests.media import wav_bytes


class RecordingDispatcher:
    def __init__(self) -> None:
        self.jobs: list[JobRef] = []
        self.emails: list[EmailMessage] = []

    async def email(self, message: EmailMessage) -> None:
        self.emails.append(message)

    async def job(self, ref: JobRef) -> None:
        self.jobs.append(ref)


class FlakyStorage:
    """Real storage whose server-side copy fails, like an outage in the middle of a job."""

    def __init__(self, inner: S3ObjectStorage) -> None:
        self._inner = inner
        self.bucket = inner.bucket

    async def copy(self, source_key: str, dest_key: str) -> None:
        raise ConnectionError("storage unreachable")

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


@pytest.fixture
async def setup(
    client: AsyncClient,
    app: FastAPI,
    settings: Settings,
    mailpit: Mailpit,
    storage: S3ObjectStorage,
) -> dict[str, Any]:
    admin = await register(client, settings)
    agent_id, _ = await invite_member(client, settings, mailpit, admin, "ravi@acme.example.com")
    dispatcher = RecordingDispatcher()
    app.state.dispatcher = dispatcher
    return {"admin": admin, "agent_id": agent_id, "dispatcher": dispatcher}


async def uploaded_call(
    client: AsyncClient, admin: Account, agent_id: str, *, tone: int = 440
) -> str:
    data = wav_bytes(1.0, tone=tone)
    ticket = (
        await client.post(
            f"{API}/calls/uploads", headers=admin.headers, json=upload_body(agent_id, data)
        )
    ).json()
    await put_file(ticket, data)
    r = await client.post(f"{API}/calls/{ticket['call_id']}/upload/complete", headers=admin.headers)
    assert r.status_code == 200, r.text
    call_id: str = ticket["call_id"]
    return call_id


def ctx(app: FastAPI, settings: Settings, storage: Any) -> JobContext:
    return JobContext(app.state.db_session_factory, storage, settings)


def mctx(
    app: FastAPI, settings: Settings, storage: Any, dispatcher: Any
) -> maintenance.MaintenanceContext:
    return maintenance.MaintenanceContext(
        app.state.db_session_factory, storage, settings, dispatcher
    )


async def sql(owner_engine: AsyncEngine, statement: str, **params: Any) -> list[Any]:
    async with owner_engine.begin() as conn:
        result = await conn.execute(text(statement), params)
        return list(result.all()) if result.returns_rows else []


async def test_complete_dispatches_one_job_after_commit(
    client: AsyncClient, setup: dict[str, Any], owner_engine: AsyncEngine
) -> None:
    call_id = await uploaded_call(client, setup["admin"], setup["agent_id"])
    [ref] = setup["dispatcher"].jobs
    rows = await sql(
        owner_engine,
        "SELECT status, kind, attempts FROM processing_jobs WHERE id = :id",
        id=ref.job_id,
    )
    assert rows == [("pending", "validate_recording", 0)]
    status = await sql(owner_engine, "SELECT status FROM calls WHERE id = :id", id=call_id)
    assert status == [("uploaded",)]


async def test_transient_failures_retry_then_give_up(
    client: AsyncClient,
    app: FastAPI,
    settings: Settings,
    setup: dict[str, Any],
    storage: S3ObjectStorage,
    owner_engine: AsyncEngine,
) -> None:
    call_id = await uploaded_call(client, setup["admin"], setup["agent_id"])
    [ref] = setup["dispatcher"].jobs
    flaky = ctx(app, settings, FlakyStorage(storage))
    outcomes = [await run_job(ref, flaky) for _ in range(settings.job_max_attempts)]
    assert [o.status for o in outcomes] == ["retry"] * (settings.job_max_attempts - 1) + ["failed"]
    assert all(o.retry_after and o.retry_after > 0 for o in outcomes[:-1])
    job = await sql(
        owner_engine,
        "SELECT status, attempts, error_code FROM processing_jobs WHERE id = :id",
        id=ref.job_id,
    )
    assert job == [("failed", settings.job_max_attempts, "processing_failed")]
    call = (await client.get(f"{API}/calls/{call_id}", headers=setup["admin"].headers)).json()
    assert (call["status"], call["failure_code"]) == ("failed", "processing_failed")
    upload_key = (
        await sql(owner_engine, "SELECT upload_key FROM recordings WHERE call_id = :id", id=call_id)
    )[0][0]
    assert await storage.head(upload_key) is None
    # A late duplicate message for the finished job changes nothing.
    assert (await run_job(ref, ctx(app, settings, storage))).status == "skipped"


async def test_a_job_another_worker_is_running_is_skipped(
    client: AsyncClient,
    app: FastAPI,
    settings: Settings,
    setup: dict[str, Any],
    storage: S3ObjectStorage,
    owner_engine: AsyncEngine,
) -> None:
    await uploaded_call(client, setup["admin"], setup["agent_id"])
    [ref] = setup["dispatcher"].jobs
    await sql(
        owner_engine,
        "UPDATE processing_jobs SET status = 'running', started_at = now(), attempts = 1 "
        "WHERE id = :id",
        id=ref.job_id,
    )
    assert (await run_job(ref, ctx(app, settings, storage))).status == "skipped"
    attempts = await sql(
        owner_engine, "SELECT attempts FROM processing_jobs WHERE id = :id", id=ref.job_id
    )
    assert attempts == [(1,)]


async def test_sweep_redispatches_lost_and_stuck_jobs(
    client: AsyncClient,
    app: FastAPI,
    settings: Settings,
    setup: dict[str, Any],
    storage: S3ObjectStorage,
    owner_engine: AsyncEngine,
) -> None:
    admin, agent = setup["admin"], setup["agent_id"]
    lost_call = await uploaded_call(client, admin, agent, tone=500)
    stuck_call = await uploaded_call(client, admin, agent, tone=600)
    dead_call = await uploaded_call(client, admin, agent, tone=700)
    fresh_call = await uploaded_call(client, admin, agent, tone=800)
    lost, stuck, dead, _fresh = setup["dispatcher"].jobs
    await sql(
        owner_engine,
        "UPDATE processing_jobs SET enqueued_at = now() - interval '1 hour' WHERE id = :id",
        id=lost.job_id,
    )
    await sql(
        owner_engine,
        "UPDATE processing_jobs SET status = 'running', attempts = 1, "
        "started_at = now() - interval '2 hours' WHERE id = :id",
        id=stuck.job_id,
    )
    await sql(
        owner_engine,
        "UPDATE processing_jobs SET status = 'running', attempts = max_attempts, "
        "started_at = now() - interval '2 hours' WHERE id = :id",
        id=dead.job_id,
    )
    sweeper = RecordingDispatcher()
    result = await maintenance.dispatch_pending_jobs(mctx(app, settings, storage, sweeper))
    assert result == {"dispatched": 2, "failed": 1}
    assert {r.job_id for r in sweeper.jobs} == {lost.job_id, stuck.job_id}
    statuses = dict(
        await sql(
            owner_engine,
            "SELECT id::text, status FROM calls WHERE id::text = ANY(:ids)",
            ids=[lost_call, stuck_call, dead_call, fresh_call],
        )
    )
    assert statuses == {
        lost_call: "uploaded",
        stuck_call: "uploaded",
        dead_call: "failed",
        fresh_call: "uploaded",
    }
    # Running it again immediately finds nothing new (no duplicate dispatches).
    again = await maintenance.dispatch_pending_jobs(
        mctx(app, settings, storage, RecordingDispatcher())
    )
    assert again == {"dispatched": 0, "failed": 0}


async def test_abandoned_uploads_and_leftover_staging_objects_are_removed(
    client: AsyncClient,
    app: FastAPI,
    settings: Settings,
    setup: dict[str, Any],
    storage: S3ObjectStorage,
    owner_engine: AsyncEngine,
) -> None:
    admin, agent = setup["admin"], setup["agent_id"]
    data = wav_bytes(1.0, tone=900)
    ticket = (
        await client.post(
            f"{API}/calls/uploads", headers=admin.headers, json=upload_body(agent, data)
        )
    ).json()
    await put_file(ticket, data)  # sent but never completed
    await sql(
        owner_engine,
        "UPDATE recordings SET created_at = now() - interval '2 days' WHERE call_id = :id",
        id=ticket["call_id"],
    )
    # A validated call whose staging key was written to again before its URL expired.
    done_call = await uploaded_call(client, admin, agent, tone=950)
    [(done_staging,)] = await sql(
        owner_engine, "SELECT upload_key FROM recordings WHERE call_id = :id", id=done_call
    )
    await storage.put_bytes(done_staging, b"RIFF late write", "audio/wav")
    await sql(
        owner_engine,
        "UPDATE recordings SET status = 'verified', "
        "upload_expires_at = now() - interval '1 minute' WHERE call_id = :id",
        id=done_call,
    )

    result = await maintenance.expire_abandoned_uploads(mctx(app, settings, storage, None))
    assert result == {"expired": 1, "staging_cleaned": 1}
    call = (await client.get(f"{API}/calls/{ticket['call_id']}", headers=admin.headers)).json()
    assert (call["status"], call["failure_code"]) == ("failed", "upload_abandoned")
    [(abandoned_staging,)] = await sql(
        owner_engine, "SELECT upload_key FROM recordings WHERE call_id = :id", id=ticket["call_id"]
    )
    assert await storage.head(abandoned_staging) is None
    assert await storage.head(done_staging) is None
    assert await maintenance.expire_abandoned_uploads(mctx(app, settings, storage, None)) == {
        "expired": 0,
        "staging_cleaned": 0,
    }


async def test_retention_deletes_only_audio_past_the_organizations_limit(
    client: AsyncClient,
    app: FastAPI,
    settings: Settings,
    setup: dict[str, Any],
    storage: S3ObjectStorage,
    owner_engine: AsyncEngine,
) -> None:
    admin, agent = setup["admin"], setup["agent_id"]
    calls = []
    for tone in (1000, 1100):
        call_id = await uploaded_call(client, admin, agent, tone=tone)
        [(key,)] = await sql(
            owner_engine, "SELECT storage_key FROM recordings WHERE call_id = :id", id=call_id
        )
        await storage.put_bytes(key, wav_bytes(0.5, tone=tone), "audio/wav")  # the final object
        calls.append((call_id, key))
    (old_call, old_key), (new_call, new_key) = calls
    # Retention is 30 days (trial). One recording is 31 days old, the other 29.
    for call_id, days in ((old_call, 31), (new_call, 29)):
        await sql(
            owner_engine,
            "UPDATE recordings SET status = 'verified', "
            "verified_at = now() - make_interval(days => :d) WHERE call_id = :id",
            id=call_id,
            d=days,
        )
    result = await maintenance.apply_retention(mctx(app, settings, storage, None))
    assert result == {"recordings_purged": 1, "transcripts_purged": 0}
    assert await storage.head(old_key) is None
    assert await storage.head(new_key) is not None
    old = (await client.get(f"{API}/calls/{old_call}", headers=admin.headers)).json()
    assert (old["recording"]["status"], old["recording"]["purge_reason"]) == ("purged", "retention")
    assert old["status"] == "uploaded"  # the call and its metadata stay
    r = await client.post(f"{API}/calls/{old_call}/recording/playback", headers=admin.headers)
    assert "retention" in r.json()["error"]["message"]
    audit = await sql(
        owner_engine,
        "SELECT metadata->>'recordings' FROM audit_logs "
        "WHERE action = 'recording.retention_purged'",
    )
    assert audit == [("1",)]


async def test_old_sessions_are_cleaned_up(
    client: AsyncClient,
    app: FastAPI,
    settings: Settings,
    setup: dict[str, Any],
    storage: S3ObjectStorage,
    owner_engine: AsyncEngine,
) -> None:
    admin: Account = setup["admin"]
    await sql(
        owner_engine,
        "UPDATE user_sessions SET expires_at = now() - interval '40 days' WHERE user_id = :id",
        id=admin.user_id,
    )
    [(before,)] = await sql(owner_engine, "SELECT count(*) FROM user_sessions")
    result = await maintenance.cleanup_sessions(mctx(app, settings, storage, None))
    [(after,)] = await sql(owner_engine, "SELECT count(*) FROM user_sessions")
    assert result["sessions"] >= 1
    assert after == before - result["sessions"]
    assert (await client.get(f"{API}/me", headers=admin.headers)).status_code == 401


async def test_real_celery_worker_delivers_email(settings: Settings, mailpit: Mailpit) -> None:
    """The production path: the API publishes to Redis, a Celery worker picks it up."""
    from celery.contrib.testing.worker import start_worker
    from redis import Redis

    from app.integrations.email.sender import SmtpEmailSender
    from app.workers import tasks  # noqa: F401  (registers the tasks)
    from app.workers.celery_app import celery_app
    from app.workers.dispatch import CeleryDispatcher, producer

    Redis.from_url(settings.celery_broker_url).flushdb()  # test broker DB only
    dispatcher = CeleryDispatcher(producer(settings.celery_broker_url), SmtpEmailSender(settings))
    with start_worker(celery_app, pool="solo", perform_ping_check=False, shutdown_timeout=10):
        await dispatcher.email(
            EmailMessage(to="queue@acme.example.com", subject="Via Celery", text="hello")
        )
        for _ in range(50):
            if await mailpit.messages_to("queue@acme.example.com", wait=0.2):
                break
            await asyncio.sleep(0.2)
    [message] = await mailpit.messages_to("queue@acme.example.com")
    assert message["Subject"] == "Via Celery"


async def test_email_falls_back_to_direct_send_when_the_broker_is_down(
    settings: Settings, mailpit: Mailpit, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.integrations.email.sender import SmtpEmailSender
    from app.workers.dispatch import CeleryDispatcher, producer

    # Celery prefers the CELERY_BROKER_URL environment variable over the URL passed in code.
    monkeypatch.setenv("CELERY_BROKER_URL", "redis://localhost:1/0")
    dead = CeleryDispatcher(producer("redis://localhost:1/0"), SmtpEmailSender(settings))
    await dead.email(EmailMessage(to="fallback@acme.example.com", subject="Direct", text="x"))
    [message] = await mailpit.messages_to("fallback@acme.example.com")
    assert message["Subject"] == "Direct"
