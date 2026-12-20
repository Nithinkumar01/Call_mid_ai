"""Phase 7.11: AI analysis as a background job, end to end.

The pipeline runs for real (inline dispatch): upload, validation (ffprobe), transcription (test
provider), then analysis. Analysis uses either the mock model, or the real OpenAI-compatible
adapter over real HTTP against a small local server whose replies each test scripts (invalid
JSON, a valid analysis, an outage), so every failure path is exercised without an API key.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.cli import _create_platform_admin
from app.core.config import Settings
from app.services import maintenance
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
from tests.api.test_transcription import TEST_PROFILE, configure
from tests.media import wav_bytes
from tests.unit.test_sentiment_analysis import answer

MOCK = {"name": "dev-mock", "label": "Mock analysis model", "provider": "test"}


class _Chat(BaseHTTPRequestHandler):
    replies: list[tuple[int, str]] = []
    requests: list[dict[str, Any]] = []

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).requests.append(body)
        status, content = type(self).replies.pop(0) if type(self).replies else (500, "")
        payload = {
            "model": "local-model",
            "choices": [
                {"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}
            ],
            "usage": {"prompt_tokens": 1500, "completion_tokens": 250},
        }
        data = json.dumps(payload if status == 200 else {"error": {"message": "busy"}}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args: Any) -> None:
        pass


@pytest.fixture
def chat() -> Iterator[type[_Chat]]:
    _Chat.replies, _Chat.requests = [], []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Chat)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    _Chat.url = f"http://127.0.0.1:{server.server_address[1]}/v1"  # type: ignore[attr-defined]
    try:
        yield _Chat
    finally:
        server.shutdown()


@pytest.fixture(autouse=True)
def _bucket(storage: Any) -> None:
    """These tests upload real audio."""


@pytest.fixture
async def org(client: AsyncClient, settings: Settings, mailpit: Mailpit) -> dict[str, Any]:
    assert await _create_platform_admin("root@callmind.example.com", "Root", STRONG_PASSWORD) == 0
    root = await login(client, settings, "root@callmind.example.com")
    await configure(client, root, TEST_PROFILE, active="dev-test")
    admin = await register(client, settings)
    agent_id, agent = await invite_member(client, settings, mailpit, admin, "ravi@acme.example.com")
    return {"root": root, "admin": admin, "agent_id": agent_id, "agent": agent}


async def set_analysis(client: AsyncClient, root: Account, profile: dict[str, Any] | None) -> None:
    body = {
        "profiles": [profile] if profile else [],
        "active_profile": profile["name"] if profile else None,
    }
    r = await client.put(f"{API}/platform/ai/analysis", headers=root.headers, json=body)
    assert r.status_code == 200, r.text


def local_profile(chat: type[_Chat], monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    monkeypatch.setenv("AI_KEY_LOCAL_JOB", "sk-local")
    return {
        "name": "local",
        "label": "Local chat server",
        "base_url": chat.url,  # type: ignore[attr-defined]
        "model": "local-model",
        "api_key_env": "AI_KEY_LOCAL_JOB",
        "input_price_per_million": "1",
        "output_price_per_million": "2",
    }


async def new_call(client: AsyncClient, org: dict[str, Any], tone: int) -> str:
    r = await upload_call(client, org["admin"], org["agent_id"], wav_bytes(11.0, tone=tone))
    call_id: str = r.json()["id"]
    return call_id


async def detail(client: AsyncClient, org: dict[str, Any], call_id: str) -> dict[str, Any]:
    body: dict[str, Any] = (
        await client.get(f"{API}/calls/{call_id}", headers=org["admin"].headers)
    ).json()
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


def sweep_ctx(app: FastAPI, settings: Settings, storage: Any) -> maintenance.MaintenanceContext:
    return maintenance.MaintenanceContext(
        app.state.db_session_factory, storage, settings, app.state.dispatcher
    )


# --- the happy path ----------------------------------------------------------------------------


async def test_calls_are_analysed_automatically_after_transcription(
    client: AsyncClient, org: dict[str, Any], owner_engine: AsyncEngine
) -> None:
    await set_analysis(client, org["root"], MOCK)
    call_id = await new_call(client, org, 440)
    call = await detail(client, org, call_id)
    assert call["status"] == "analyzed"
    assert call["has_insights"] is True
    assert call["can_reanalyze"] is True
    assert [k for k, *_ in await jobs(owner_engine, call_id)] == [
        "validate_recording",
        "transcribe_call",
        "analyze_call",
    ]
    insight = (
        await client.get(f"{API}/calls/{call_id}/insights", headers=org["admin"].headers)
    ).json()
    assert insight["is_test_data"] is True
    assert insight["profile"] == "dev-mock"
    assert insight["result"]["repaired"] is False


async def test_calls_wait_until_an_analysis_model_is_selected(
    client: AsyncClient,
    app: FastAPI,
    settings: Settings,
    storage: Any,
    org: dict[str, Any],
    owner_engine: AsyncEngine,
) -> None:
    call_id = await new_call(client, org, 500)
    assert (await detail(client, org, call_id))["status"] == "transcribed"
    assert [k for k, *_ in await jobs(owner_engine, call_id)] == [
        "validate_recording",
        "transcribe_call",
    ]
    r = await client.post(f"{API}/calls/{call_id}/analysis/retry", headers=org["admin"].headers)
    assert r.json()["error"]["code"] == "analysis_not_configured"

    await set_analysis(client, org["root"], MOCK)
    ctx = sweep_ctx(app, settings, storage)
    assert await maintenance.queue_waiting_analyses(ctx) == {"queued": 1}
    assert (await detail(client, org, call_id))["status"] == "analyzed"
    assert await maintenance.queue_waiting_analyses(ctx) == {"queued": 0}


# --- the real adapter over HTTP: repair, failure, outage -----------------------------------------


async def test_an_unusable_answer_is_repaired(
    client: AsyncClient, org: dict[str, Any], chat: type[_Chat], monkeypatch: pytest.MonkeyPatch
) -> None:
    await set_analysis(client, org["root"], local_profile(chat, monkeypatch))
    chat.replies = [(200, "Sure! Here is the analysis: {not json"), (200, json.dumps(answer()))]
    call_id = await new_call(client, org, 600)
    assert (await detail(client, org, call_id))["status"] == "analyzed"
    insight = (
        await client.get(f"{API}/calls/{call_id}/insights", headers=org["admin"].headers)
    ).json()
    assert insight["result"]["repaired"] is True
    assert insight["is_test_data"] is False
    assert (insight["input_tokens"], insight["output_tokens"]) == (3_000, 500)  # both attempts
    assert insight["estimated_cost_usd"] == "0.004"  # 3,000 * $1/M + 500 * $2/M
    assert len(chat.requests) == 2
    assert "could not be used" in chat.requests[1]["messages"][1]["content"]
    # The transcript reached the model fenced as untrusted data.
    assert "<<<TRANSCRIPT " in chat.requests[0]["messages"][1]["content"]


async def test_two_unusable_answers_fail_the_analysis_not_the_call(
    client: AsyncClient,
    app: FastAPI,
    settings: Settings,
    storage: Any,
    org: dict[str, Any],
    chat: type[_Chat],
    monkeypatch: pytest.MonkeyPatch,
    owner_engine: AsyncEngine,
) -> None:
    await set_analysis(client, org["root"], local_profile(chat, monkeypatch))
    chat.replies = [(200, "nope"), (200, json.dumps({"sentiment": {}}))]
    call_id = await new_call(client, org, 700)
    call = await detail(client, org, call_id)
    assert (call["status"], call["failure_code"]) == ("transcribed", "analysis_invalid_output")
    assert call["has_transcript"] is True  # the transcript is still there and usable
    assert (await jobs(owner_engine, call_id))[-1] == (
        "analyze_call",
        "failed",
        "analysis_invalid_output",
    )
    # The sweep doesn't retry a real failure on its own, however old it is: the job is aged past
    # the sweep's 30-minute wait, so only the real-failure rule can hold it back...
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE processing_jobs SET created_at = now() - interval '2 hours' "
                "WHERE call_id = :id"
            ),
            {"id": call_id},
        )
    assert await maintenance.queue_waiting_analyses(sweep_ctx(app, settings, storage)) == {
        "queued": 0
    }
    # ...but a person can, once the model behaves.
    chat.replies = [(200, json.dumps(answer()))]
    r = await client.post(f"{API}/calls/{call_id}/analysis/retry", headers=org["admin"].headers)
    assert r.status_code == 200, r.text
    call = await detail(client, org, call_id)
    assert (call["status"], call["failure_code"]) == ("analyzed", None)


async def test_a_missing_key_keeps_the_call_waiting(
    client: AsyncClient, org: dict[str, Any], owner_engine: AsyncEngine
) -> None:
    profile = {
        **MOCK,
        "name": "keyless",
        "provider": "openai_compatible",
        "base_url": "https://api.example.com/v1",
        "model": "m",
        "api_key_env": "AI_KEY_NOT_SET_FOR_JOB",
    }
    await set_analysis(client, org["root"], profile)
    call_id = await new_call(client, org, 800)
    call = await detail(client, org, call_id)
    assert (call["status"], call["failure_code"]) == ("transcribed", None)  # waiting, not failed
    assert (await jobs(owner_engine, call_id))[-1] == (
        "analyze_call",
        "failed",
        "analysis_config_error",
    )


async def test_outages_are_retried(
    client: AsyncClient,
    org: dict[str, Any],
    chat: type[_Chat],
    monkeypatch: pytest.MonkeyPatch,
    owner_engine: AsyncEngine,
) -> None:
    await set_analysis(client, org["root"], local_profile(chat, monkeypatch))
    chat.replies = [(503, "")]
    call_id = await new_call(client, org, 900)
    assert (await jobs(owner_engine, call_id))[-1] == ("analyze_call", "pending", "transient_error")
    assert (await detail(client, org, call_id))["status"] == "analyzing"


# --- analyse again --------------------------------------------------------------------------------


async def test_analyse_again_replaces_the_insight_and_respects_permissions(
    client: AsyncClient, org: dict[str, Any], owner_engine: AsyncEngine
) -> None:
    await set_analysis(client, org["root"], MOCK)
    call_id = await new_call(client, org, 1000)
    first = (
        await client.get(f"{API}/calls/{call_id}/insights", headers=org["admin"].headers)
    ).json()
    r = await client.post(f"{API}/calls/{call_id}/analysis/retry", headers=org["admin"].headers)
    assert r.status_code == 200
    second = (
        await client.get(f"{API}/calls/{call_id}/insights", headers=org["admin"].headers)
    ).json()
    assert second["id"] != first["id"]
    async with owner_engine.connect() as conn:
        count = (
            await conn.execute(
                text("SELECT count(*) FROM ai_insights WHERE call_id = :id"), {"id": call_id}
            )
        ).scalar_one()
    assert count == 1
    # Agents without upload rights can't trigger analysis.
    r = await client.post(f"{API}/calls/{call_id}/analysis/retry", headers=org["agent"].headers)
    assert r.status_code == 403
