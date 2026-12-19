from __future__ import annotations

import json
import logging

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import BaseModel

from app.core.errors import ConflictError


class Payload(BaseModel):
    email: str
    password: str


@pytest.fixture
def app_with_test_routes(app: FastAPI) -> FastAPI:
    @app.get("/_test/boom")
    async def boom() -> None:
        raise RuntimeError("database password is hunter2")

    @app.get("/_test/conflict")
    async def conflict() -> None:
        raise ConflictError("Email already registered.", code="email_taken")

    @app.post("/_test/validate")
    async def validate(payload: Payload) -> dict[str, str]:
        return {"email": payload.email}

    return app


async def test_request_id_is_generated(client: AsyncClient) -> None:
    response = await client.get("/health/live")
    assert len(response.headers["X-Request-ID"]) == 32


async def test_valid_incoming_request_id_is_propagated(client: AsyncClient) -> None:
    response = await client.get("/health/live", headers={"X-Request-ID": "abc-12345-xyz"})
    assert response.headers["X-Request-ID"] == "abc-12345-xyz"


async def test_malicious_request_id_is_replaced(client: AsyncClient) -> None:
    response = await client.get("/health/live", headers={"X-Request-ID": "bad\nvalue<script>"})
    assert response.headers["X-Request-ID"] != "bad\nvalue<script>"
    assert len(response.headers["X-Request-ID"]) == 32


async def test_unknown_route_uses_error_envelope(client: AsyncClient) -> None:
    response = await client.get("/api/v1/does-not-exist")
    assert response.status_code == 404
    error = response.json()["error"]
    assert error["code"] == "not_found"
    assert error["request_id"] == response.headers["X-Request-ID"]


async def test_method_not_allowed(client: AsyncClient) -> None:
    response = await client.delete("/health/live")
    assert response.status_code == 405
    assert response.json()["error"]["code"] == "method_not_allowed"


async def test_unhandled_exception_returns_generic_500_without_leaking(
    app_with_test_routes: FastAPI, client: AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.ERROR):
        response = await client.get("/_test/boom")
    assert response.status_code == 500
    body = response.json()
    assert body["error"]["code"] == "internal_error"
    assert "hunter2" not in response.text
    assert response.headers["X-Request-ID"] == body["error"]["request_id"]
    # ...but the real cause is logged for operators.
    assert any("unhandled_exception" in r.getMessage() for r in caplog.records)


async def test_app_error_maps_to_status_and_code(
    app_with_test_routes: FastAPI, client: AsyncClient
) -> None:
    response = await client.get("/_test/conflict")
    assert response.status_code == 409
    assert response.json()["error"] == {
        "code": "email_taken",
        "message": "Email already registered.",
        "request_id": response.headers["X-Request-ID"],
    }


async def test_validation_errors_do_not_echo_input(
    app_with_test_routes: FastAPI, client: AsyncClient
) -> None:
    response = await client.post("/_test/validate", json={"email": "a@b.co", "password": 123456789})
    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "validation_error"
    assert body["error"]["details"][0]["loc"] == ["body", "password"]
    assert "123456789" not in response.text


async def test_security_headers(client: AsyncClient) -> None:
    response = await client.get("/health/live")
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Referrer-Policy"] == "no-referrer"
    assert "default-src 'none'" in response.headers["Content-Security-Policy"]
    assert response.headers["Cache-Control"] == "no-store"
    assert "Strict-Transport-Security" not in response.headers  # only in production


async def test_cors_allows_configured_origin(client: AsyncClient) -> None:
    response = await client.options(
        "/health/live",
        headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "GET"},
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"


async def test_cors_rejects_unknown_origin(client: AsyncClient) -> None:
    response = await client.get("/health/live", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in response.headers


def test_json_log_format_includes_request_context() -> None:
    from app.core.context import request_id_var
    from app.core.logging import JsonFormatter

    token = request_id_var.set("req-123456")
    try:
        record = logging.LogRecord("x", logging.INFO, __file__, 1, "hello", (), None)
        record.status = 201
        line = json.loads(JsonFormatter().format(record))
    finally:
        request_id_var.reset(token)
    assert line["message"] == "hello"
    assert line["request_id"] == "req-123456"
    assert line["status"] == 201
