"""Health endpoints.

* ``/health/live``  — the process is up (used by container orchestrators to restart it).
* ``/health/ready`` — dependencies (database, Redis, object storage) are reachable; returns 503
  otherwise, so load balancers stop routing traffic to an instance that cannot serve it.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

logger = logging.getLogger(__name__)

HealthCheck = Callable[[], Awaitable[None]]

router = APIRouter(prefix="/health", tags=["health"])


class LiveResponse(BaseModel):
    status: Literal["ok"] = "ok"


class CheckResult(BaseModel):
    status: Literal["ok", "error"]
    latency_ms: float


class ReadyResponse(BaseModel):
    status: Literal["ok", "degraded"]
    version: str
    checks: dict[str, CheckResult]


@router.get("/live", response_model=LiveResponse)
async def live() -> LiveResponse:
    return LiveResponse()


@router.get(
    "/ready",
    response_model=ReadyResponse,
    responses={503: {"model": ReadyResponse, "description": "A dependency is unavailable"}},
)
async def ready(request: Request, response: Response) -> ReadyResponse:
    checks: dict[str, HealthCheck] = request.app.state.health_checks
    timeout: float = request.app.state.settings.health_check_timeout_seconds
    names = list(checks)
    results = await asyncio.gather(*(_run(name, checks[name], timeout) for name in names))
    by_name = dict(zip(names, results, strict=True))
    healthy = all(r.status == "ok" for r in results)
    if not healthy:
        response.status_code = 503
    return ReadyResponse(
        status="ok" if healthy else "degraded",
        version=request.app.state.settings.app_version,
        checks=by_name,
    )


async def _run(name: str, check: HealthCheck, limit_seconds: float) -> CheckResult:
    started = time.perf_counter()
    try:
        async with asyncio.timeout(limit_seconds):
            await check()
        status: Literal["ok", "error"] = "ok"
    except Exception as exc:
        # Details stay in the logs; the response only says which dependency failed.
        logger.warning("health_check_failed", extra={"check": name, "error": repr(exc)})
        status = "error"
    return CheckResult(status=status, latency_ms=round((time.perf_counter() - started) * 1000, 2))
