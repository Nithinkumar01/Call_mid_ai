"""Transcription end to end (STT-01 to STT-07) and the platform's model selection.

Real storage, real ffmpeg (channel split, resampling, chunking) and the real job pipeline. The
speech-to-text model is the development-only test provider, or an OpenAI-compatible profile
aimed at an unreachable address, a missing key, etc. A live run against a real provider needs
its API key and is reported separately.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.cli import _create_platform_admin
from app.core.config import Settings
from app.integrations.storage.s3 import S3ObjectStorage
from app.services import maintenance
from app.services.processing import JobContext, run_job
from app.workers.dispatch import JobRef
from tests.api.conftest import (
    API,
    STRONG_PASSWORD,
    Account,
    Mailpit,
    invite_member,
    login,
    register,
    upload_call,
)
from tests.media import stereo_wav_bytes, wav_bytes

TEST_PROFILE = {
    "name": "dev-test",
    "label": "Test provider",
    "provider": "test",
    "supports_speakers": True,
    "response_format": "diarized_json",
}
OPENAI_PROFILE = {
    "name": "openai-diarize",
    "label": "OpenAI — gpt-4o-transcribe-diarize",
    "base_url": "https://api.openai.com/v1",
    "model": "gpt-4o-transcribe-diarize",
    "api_key_env": "AI_KEY_OPENAI_TESTS_ABSENT",
    "response_format": "diarized_json",
    "supports_speakers": True,
    "extra_params": {"chunking_strategy": "auto"},
}


@pytest.fixture(autouse=True)
def _bucket(storage: S3ObjectStorage) -> None:
    """Every test here uses the test bucket."""


@pytest.fixture
async def setup(client: AsyncClient, settings: Settings, mailpit: Mailpit) -> dict[str, Any]:
    assert await _create_platform_admin("root@callmind.example.com", "Root", STRONG_PASSWORD) == 0
    root = await login(client, settings, "root@callmind.example.com")
    admin = await register(client, settings)
    agent_id, agent = await invite_member(client, settings, mailpit, admin, "ravi@acme.example.com")
    return {"root": root, "admin": admin, "agent_id": agent_id, "agent": agent}


async def configure(
    client: AsyncClient, root: Account, *profiles: dict[str, Any], active: str | None
) -> Any:
    r = await client.put(
        f"{API}/platform/ai/transcription",
        headers=root.headers,
        json={"profiles": list(profiles), "active_profile": active},
    )
    assert r.status_code == 200, r.text
    return r.json()


async def call(client: AsyncClient, admin: Account, call_id: str) -> dict[str, Any]:
    r = await client.get(f"{API}/calls/{call_id}", headers=admin.headers)
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


async def jobs(owner_engine: AsyncEngine, call_id: str) -> list[tuple[str, str, str | None]]:
    async with owner_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT kind, status, error_code FROM processing_jobs "
                "WHERE call_id = :id ORDER BY created_at"
            ),
            {"id": call_id},
        )
    return [tuple(r) for r in rows]  # type: ignore[misc]


# --- model selection (platform admin) --------------------------------------------------------


async def test_platform_admin_selects_the_model(
    client: AsyncClient,
    setup: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    owner_engine: AsyncEngine,
) -> None:
    root, admin = setup["root"], setup["admin"]
    empty = (await client.get(f"{API}/platform/ai/transcription", headers=root.headers)).json()
    assert empty["settings"] == {"active_profile": None, "profiles": []}
    assert empty["test_provider_allowed"] is True

    monkeypatch.setenv("AI_KEY_OPENAI_TESTS_PRESENT", "sk-never-shown")
    present = {**OPENAI_PROFILE, "name": "openai-ok", "api_key_env": "AI_KEY_OPENAI_TESTS_PRESENT"}
    body = await configure(client, root, TEST_PROFILE, OPENAI_PROFILE, present, active="dev-test")
    assert {s["name"]: s["key_configured"] for s in body["status"]} == {
        "dev-test": True,  # needs no key
        "openai-diarize": False,
        "openai-ok": True,
    }
    assert "AI_KEY_OPENAI_TESTS_PRESENT" in body["available_key_names"]
    assert "sk-never-shown" not in str(body)

    # Only the platform admin, and only AI_KEY_* variables.
    for method in ("GET", "PUT"):
        r = await client.request(
            method, f"{API}/platform/ai/transcription", headers=admin.headers, json={"profiles": []}
        )
        assert r.status_code == 403
    bad = {**OPENAI_PROFILE, "api_key_env": "DB_OWNER_PASSWORD"}
    r = await client.put(
        f"{API}/platform/ai/transcription",
        headers=root.headers,
        json={"profiles": [bad], "active_profile": None},
    )
    assert r.status_code == 422
    async with owner_engine.connect() as conn:
        audit = (
            await conn.execute(
                text("SELECT action FROM audit_logs WHERE action = 'platform.ai_settings_updated'")
            )
        ).all()
    assert len(audit) == 1


async def test_check_a_profile_before_using_it(
    client: AsyncClient, setup: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup["root"]

    async def check(profile: dict[str, Any]) -> dict[str, Any]:
        r = await client.post(
            f"{API}/platform/ai/transcription/test", headers=root.headers, json={"profile": profile}
        )
        assert r.status_code == 200, r.text
        body: dict[str, Any] = r.json()
        return body

    ok = await check(TEST_PROFILE)
    assert ok["ok"] is True
    missing = await check(OPENAI_PROFILE)
    assert missing["ok"] is False
    assert "AI_KEY_OPENAI_TESTS_ABSENT" in missing["message"]
    monkeypatch.setenv("AI_KEY_UNREACHABLE", "sk-x")
    unreachable = await check(
        {**OPENAI_PROFILE, "base_url": "http://127.0.0.1:9/v1", "api_key_env": "AI_KEY_UNREACHABLE"}
    )
    assert unreachable["ok"] is False
    assert "reach" in unreachable["message"]
    assert "sk-x" not in unreachable["message"]


# --- the pipeline ----------------------------------------------------------------------------


async def test_upload_is_transcribed_with_estimated_speaker_roles(
    client: AsyncClient, setup: dict[str, Any], owner_engine: AsyncEngine
) -> None:
    admin = setup["admin"]
    await configure(client, setup["root"], TEST_PROFILE, active="dev-test")
    r = await upload_call(client, admin, setup["agent_id"], wav_bytes(12.0), language="te")
    call_id = r.json()["id"]
    detail = await call(client, admin, call_id)
    assert detail["status"] == "transcribed", detail
    assert detail["has_transcript"] is True
    assert [k for k, *_ in await jobs(owner_engine, call_id)] == [
        "validate_recording",
        "transcribe_call",
    ]
    t = (await client.get(f"{API}/calls/{call_id}/transcript", headers=admin.headers)).json()
    assert t["is_test_data"] is True  # always labelled: the test provider isn't real speech
    assert (t["provider"], t["profile"], t["language"]) == ("test", "dev-test", "te")
    assert t["speaker_source"] == "provider"
    assert [(s["start_ms"], s["end_ms"], s["speaker"]) for s in t["segments"]] == [
        (0, 5000, "agent"),
        (5000, 10000, "customer"),
        (10000, 12000, "agent"),
    ]
    assert t["word_count"] > 0
    # The agent can read the transcript of their own call.
    r = await client.get(f"{API}/calls/{call_id}/transcript", headers=setup["agent"].headers)
    assert r.status_code == 200


async def test_stereo_calls_use_one_channel_per_speaker(
    client: AsyncClient, setup: dict[str, Any]
) -> None:
    admin = setup["admin"]
    await configure(client, setup["root"], TEST_PROFILE, active="dev-test")
    r = await client.patch(
        f"{API}/organization",
        headers=admin.headers,
        json={"settings": {"stereo_agent_channel": "right"}},
    )
    assert r.status_code == 200
    r = await upload_call(client, admin, setup["agent_id"], stereo_wav_bytes(7.0))
    t = (await client.get(f"{API}/calls/{r.json()['id']}/transcript", headers=admin.headers)).json()
    assert t["speaker_source"] == "channel"
    by_channel = {(s["channel"], s["speaker"]) for s in t["segments"]}
    assert by_channel == {(0, "customer"), (1, "agent")}  # right channel is the agent here
    assert [s["start_ms"] for s in t["segments"]] == sorted(s["start_ms"] for s in t["segments"])
    assert float(t["audio_seconds"]) == pytest.approx(14, abs=0.5)  # both channels


async def test_long_calls_are_chunked_and_times_stay_on_the_call(
    client: AsyncClient, setup: dict[str, Any]
) -> None:
    admin = setup["admin"]
    tiny = {**TEST_PROFILE, "chunk_minutes": 1}
    await configure(client, setup["root"], tiny, active="dev-test")
    r = await upload_call(client, admin, setup["agent_id"], wav_bytes(130.0, tone=300))
    t = (await client.get(f"{API}/calls/{r.json()['id']}/transcript", headers=admin.headers)).json()
    starts = [s["start_ms"] for s in t["segments"]]
    assert starts == sorted(starts)
    assert starts[-1] >= 125_000  # segments of the third chunk land at ~2:00+, not at 0:00
    assert t["segments"][-1]["end_ms"] == pytest.approx(130_000, abs=200)


async def test_calls_wait_until_a_model_is_selected(
    client: AsyncClient,
    app: FastAPI,
    settings: Settings,
    setup: dict[str, Any],
    storage: S3ObjectStorage,
    owner_engine: AsyncEngine,
) -> None:
    admin = setup["admin"]
    r = await upload_call(client, admin, setup["agent_id"], wav_bytes(3.0, tone=500))
    call_id = r.json()["id"]
    detail = await call(client, admin, call_id)
    assert detail["status"] == "queued"
    assert detail["can_reprocess"] is True
    r = await client.post(f"{API}/calls/{call_id}/transcription/retry", headers=admin.headers)
    assert r.json()["error"]["code"] == "transcription_not_configured"

    await configure(client, setup["root"], TEST_PROFILE, active="dev-test")
    ctx = maintenance.MaintenanceContext(
        app.state.db_session_factory, storage, settings, app.state.dispatcher
    )
    assert await maintenance.queue_waiting_calls(ctx) == {"queued": 1}
    assert (await call(client, admin, call_id))["status"] == "transcribed"
    assert await maintenance.queue_waiting_calls(ctx) == {"queued": 0}


async def test_configuration_problems_keep_the_call_waiting(
    client: AsyncClient, setup: dict[str, Any], owner_engine: AsyncEngine
) -> None:
    admin = setup["admin"]
    await configure(client, setup["root"], OPENAI_PROFILE, active="openai-diarize")  # key absent
    r = await upload_call(client, admin, setup["agent_id"], wav_bytes(3.0, tone=600))
    call_id = r.json()["id"]
    detail = await call(client, admin, call_id)
    assert detail["status"] == "queued"  # not failed: fixing the key is enough
    assert detail["failure_code"] is None
    assert (await jobs(owner_engine, call_id))[-1] == (
        "transcribe_call",
        "failed",
        "transcription_config_error",
    )


async def test_transient_failures_retry_then_fail_without_losing_audio(
    client: AsyncClient,
    app: FastAPI,
    settings: Settings,
    setup: dict[str, Any],
    storage: S3ObjectStorage,
    owner_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin = setup["admin"]
    monkeypatch.setenv("AI_KEY_DOWN", "sk-down")
    down = {**OPENAI_PROFILE, "base_url": "http://127.0.0.1:9/v1", "api_key_env": "AI_KEY_DOWN"}
    await configure(client, setup["root"], down, active=down["name"])
    r = await upload_call(client, admin, setup["agent_id"], wav_bytes(3.0, tone=700))
    call_id = r.json()["id"]
    assert (await jobs(owner_engine, call_id))[-1] == (
        "transcribe_call",
        "pending",
        "transient_error",
    )
    assert (await call(client, admin, call_id))["status"] == "transcribing"

    async with owner_engine.connect() as conn:
        job_id = (
            await conn.execute(
                text(
                    "SELECT id FROM processing_jobs "
                    "WHERE call_id = :id AND kind = 'transcribe_call'"
                ),
                {"id": call_id},
            )
        ).scalar_one()
    ref = JobRef(job_id, admin.organization_id, "transcribe_call")  # type: ignore[arg-type]
    ctx = JobContext(app.state.db_session_factory, storage, settings)
    outcomes = [(await run_job(ref, ctx)).status for _ in range(settings.job_max_attempts - 1)]
    assert outcomes[-1] == "failed"
    detail = await call(client, admin, call_id)
    assert (detail["status"], detail["failure_code"]) == ("failed", "transcription_failed")
    assert detail["recording"]["status"] == "verified"  # the audio is kept
    assert detail["can_play"] is True
    assert detail["can_reprocess"] is True


async def test_reprocess_replaces_the_transcript(
    client: AsyncClient, setup: dict[str, Any], owner_engine: AsyncEngine
) -> None:
    admin, agent = setup["admin"], setup["agent"]
    await configure(client, setup["root"], TEST_PROFILE, active="dev-test")
    call_id = (
        await upload_call(client, admin, setup["agent_id"], wav_bytes(6.0, tone=800))
    ).json()["id"]
    first = (await client.get(f"{API}/calls/{call_id}/transcript", headers=admin.headers)).json()

    no_speakers = {
        **TEST_PROFILE,
        "name": "plain",
        "supports_speakers": False,
        "response_format": "json",
    }
    await configure(client, setup["root"], TEST_PROFILE, no_speakers, active="plain")
    r = await client.post(f"{API}/calls/{call_id}/transcription/retry", headers=admin.headers)
    assert r.status_code == 200, r.text
    second = (await client.get(f"{API}/calls/{call_id}/transcript", headers=admin.headers)).json()
    assert second["id"] != first["id"]
    assert (second["profile"], second["speaker_source"]) == ("plain", "none")
    assert {s["speaker"] for s in second["segments"]} == {"unknown"}
    # Agents (without upload rights) can't reprocess.
    r = await client.post(f"{API}/calls/{call_id}/transcription/retry", headers=agent.headers)
    assert r.status_code == 403
    async with owner_engine.connect() as conn:
        count = (
            await conn.execute(
                text("SELECT count(*) FROM transcripts WHERE call_id = :id"), {"id": call_id}
            )
        ).scalar_one()
    assert count == 1


async def test_transcript_retention(
    client: AsyncClient,
    app: FastAPI,
    settings: Settings,
    setup: dict[str, Any],
    storage: S3ObjectStorage,
    owner_engine: AsyncEngine,
) -> None:
    admin = setup["admin"]
    await configure(client, setup["root"], TEST_PROFILE, active="dev-test")
    call_id = (
        await upload_call(client, admin, setup["agent_id"], wav_bytes(3.0, tone=900))
    ).json()["id"]
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE transcripts SET created_at = now() - interval '31 days' WHERE call_id = :id"
            ),
            {"id": call_id},
        )
    ctx = maintenance.MaintenanceContext(app.state.db_session_factory, storage, settings, None)  # type: ignore[arg-type]
    result = await maintenance.apply_retention(ctx)
    assert result["transcripts_purged"] == 1
    assert (await call(client, admin, call_id))["has_transcript"] is False
    r = await client.get(f"{API}/calls/{call_id}/transcript", headers=admin.headers)
    assert r.json()["error"]["code"] == "no_transcript"
