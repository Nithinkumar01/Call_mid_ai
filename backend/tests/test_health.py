from __future__ import annotations

from fastapi import FastAPI
from httpx import AsyncClient


async def test_live(client: AsyncClient) -> None:
    response = await client.get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_ready_reports_all_real_dependencies_ok(client: AsyncClient) -> None:
    response = await client.get("/health/ready")
    body = response.json()
    assert response.status_code == 200, body
    assert body["status"] == "ok"
    assert set(body["checks"]) == {"database", "redis", "storage"}
    assert all(c["status"] == "ok" for c in body["checks"].values())


async def test_ready_returns_503_when_a_dependency_fails(app: FastAPI, client: AsyncClient) -> None:
    async def broken() -> None:
        raise ConnectionError("db at 10.0.0.5:5432 refused connection")

    app.state.health_checks = {**app.state.health_checks, "database": broken}
    response = await client.get("/health/ready")
    body = response.json()
    assert response.status_code == 503
    assert body["status"] == "degraded"
    assert body["checks"]["database"]["status"] == "error"
    assert body["checks"]["redis"]["status"] == "ok"
    # Internal error details must not leak to clients.
    assert "10.0.0.5" not in response.text


async def test_ready_times_out_slow_dependency(app: FastAPI, client: AsyncClient) -> None:
    import asyncio

    async def hangs() -> None:
        await asyncio.sleep(60)

    app.state.settings.health_check_timeout_seconds = 0.2
    try:
        app.state.health_checks = {**app.state.health_checks, "redis": hangs}
        response = await client.get("/health/ready")
    finally:
        app.state.settings.health_check_timeout_seconds = 2.0
    assert response.status_code == 503
    assert response.json()["checks"]["redis"]["status"] == "error"


async def test_ready_fails_against_unreachable_database(settings: object) -> None:
    """Uses a real engine pointed at a closed port — not a stub."""
    from httpx import ASGITransport

    from app.core.config import Settings
    from app.main import create_app

    assert isinstance(settings, Settings)
    broken = settings.model_copy(update={"db_port": 1, "health_check_timeout_seconds": 3.0})
    application = create_app(broken)
    async with application.router.lifespan_context(application):
        transport = ASGITransport(app=application)
        async with AsyncClient(transport=transport, base_url="http://t") as c:
            response = await c.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["checks"]["database"]["status"] == "error"


async def test_openapi_docs_available_outside_production(client: AsyncClient) -> None:
    assert (await client.get("/api/docs")).status_code == 200
    schema = (await client.get("/api/openapi.json")).json()
    assert "/health/ready" in schema["paths"]
