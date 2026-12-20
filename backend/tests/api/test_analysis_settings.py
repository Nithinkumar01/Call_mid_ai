"""Phase 7.3: analysis (LLM) model settings in the platform's AI settings.

"Test connection" is exercised three ways: the mock model, a profile whose key is missing, and
the real OpenAI-compatible adapter over real HTTP against a small local server that answers like
a chat-completions API (no external service, no key leaves the machine).
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.cli import _create_platform_admin
from app.core.config import Settings
from tests.api.conftest import API, STRONG_PASSWORD, Account, login, register

MOCK = {"name": "dev-mock", "label": "Mock analysis model", "provider": "test"}
OPENAI = {
    "name": "openai-chat",
    "label": "OpenAI chat",
    "base_url": "https://api.openai.com/v1",
    "model": "example-model",
    "api_key_env": "AI_KEY_ANALYSIS_TESTS_ABSENT",
    "input_price_per_million": "2.50",
    "output_price_per_million": "10.00",
}


class _ChatServer(BaseHTTPRequestHandler):
    """Answers POST /v1/chat/completions like an OpenAI-compatible server."""

    requests: list[dict[str, Any]] = []

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).requests.append(
            {"path": self.path, "auth": self.headers.get("Authorization"), "body": body}
        )
        answer = {
            "model": body["model"] + "-2026-12",
            "choices": [
                {
                    "message": {"role": "assistant", "content": '{"reply": "ok"}'},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 1000, "completion_tokens": 200},
        }
        data = json.dumps(answer).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args: Any) -> None:  # keep test output quiet
        pass


@pytest.fixture
def chat_server() -> Iterator[str]:
    _ChatServer.requests = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _ChatServer)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/v1"
    finally:
        server.shutdown()


@pytest.fixture
async def accounts(client: AsyncClient, settings: Settings) -> dict[str, Account]:
    assert await _create_platform_admin("root@callmind.example.com", "Root", STRONG_PASSWORD) == 0
    return {
        "root": await login(client, settings, "root@callmind.example.com"),
        "admin": await register(client, settings),
    }


async def test_platform_admin_saves_and_selects_analysis_models(
    client: AsyncClient, accounts: dict[str, Account], owner_engine: AsyncEngine
) -> None:
    root = accounts["root"]
    r = await client.get(f"{API}/platform/ai/analysis", headers=root.headers)
    assert r.json()["settings"] == {"active_profile": None, "profiles": []}

    r = await client.put(
        f"{API}/platform/ai/analysis",
        headers=root.headers,
        json={"profiles": [MOCK, OPENAI], "active_profile": "dev-mock"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["settings"]["active_profile"] == "dev-mock"
    assert {s["name"]: s["key_configured"] for s in body["status"]} == {
        "dev-mock": True,
        "openai-chat": False,
    }
    saved = next(p for p in body["settings"]["profiles"] if p["name"] == "openai-chat")
    assert (saved["input_price_per_million"], saved["output_price_per_million"]) == (
        "2.50",
        "10.00",
    )

    # Transcription settings are separate and untouched.
    r = await client.get(f"{API}/platform/ai/transcription", headers=root.headers)
    assert r.json()["settings"]["profiles"] == []

    async with owner_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT resource_id FROM audit_logs "
                    "WHERE action = 'platform.ai_settings_updated'"
                )
            )
        ).all()
    assert [r.resource_id for r in rows] == ["analysis"]


@pytest.mark.parametrize(
    "bad",
    [
        {"api_key_env": "DB_OWNER_PASSWORD"},
        {"input_price_per_million": "-1"},
        {"base_url": "https://user:pw@example.com/v1"},
        {"extra_params": {"messages": "x"}},
    ],
)
async def test_invalid_profiles_are_refused(
    client: AsyncClient, accounts: dict[str, Account], bad: dict[str, Any]
) -> None:
    r = await client.put(
        f"{API}/platform/ai/analysis",
        headers=accounts["root"].headers,
        json={"profiles": [{**OPENAI, **bad}], "active_profile": None},
    )
    assert r.status_code == 422


async def test_only_platform_admins(client: AsyncClient, accounts: dict[str, Account]) -> None:
    admin = accounts["admin"]
    for method, path, body in (
        ("GET", "/platform/ai/analysis", None),
        ("PUT", "/platform/ai/analysis", {"profiles": [], "active_profile": None}),
        ("POST", "/platform/ai/analysis/test", {"profile": MOCK}),
    ):
        r = await client.request(method, f"{API}{path}", headers=admin.headers, json=body)
        assert r.status_code == 403


async def test_connection_test_with_mock_and_missing_key(
    client: AsyncClient, accounts: dict[str, Account]
) -> None:
    root = accounts["root"]
    r = await client.post(
        f"{API}/platform/ai/analysis/test", headers=root.headers, json={"profile": MOCK}
    )
    body = r.json()
    assert body["ok"] is True
    assert body["model"] == "test-analyzer"
    r = await client.post(
        f"{API}/platform/ai/analysis/test", headers=root.headers, json={"profile": OPENAI}
    )
    body = r.json()
    assert body["ok"] is False
    assert "AI_KEY_ANALYSIS_TESTS_ABSENT" in body["message"]


async def test_connection_test_over_real_http(
    client: AsyncClient,
    accounts: dict[str, Account],
    chat_server: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AI_KEY_LOCAL_CHAT", "sk-local-secret")
    profile = {**OPENAI, "base_url": chat_server, "api_key_env": "AI_KEY_LOCAL_CHAT"}
    r = await client.post(
        f"{API}/platform/ai/analysis/test",
        headers=accounts["root"].headers,
        json={"profile": profile},
    )
    body = r.json()
    assert body["ok"] is True, body
    assert body["model"] == "example-model-2026-12"
    assert (body["input_tokens"], body["output_tokens"]) == (1000, 200)
    # 1000 * $2.50/M + 200 * $10/M = $0.0025 + $0.002 = $0.0045
    assert body["estimated_cost_usd"] == "0.0045"
    assert "sk-local-secret" not in json.dumps(body)

    [request] = _ChatServer.requests
    assert request["path"] == "/v1/chat/completions"
    assert request["auth"] == "Bearer sk-local-secret"
    assert request["body"]["response_format"]["type"] == "json_schema"
    assert request["body"]["model"] == "example-model"


async def test_unreachable_server_is_reported(
    client: AsyncClient, accounts: dict[str, Account], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AI_KEY_DOWN", "sk")
    profile = {**OPENAI, "base_url": "http://127.0.0.1:9/v1", "api_key_env": "AI_KEY_DOWN"}
    r = await client.post(
        f"{API}/platform/ai/analysis/test",
        headers=accounts["root"].headers,
        json={"profile": profile},
    )
    body = r.json()
    assert body["ok"] is False
    assert "reach" in body["message"]
