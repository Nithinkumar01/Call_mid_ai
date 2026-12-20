"""Phase 11 security sweep over every route the API publishes (from the OpenAPI schema).

1. Only the sign-in endpoints and health checks work without a token; everything else is 401.
2. No route fails with a server error for any role, given unknown ids and empty or junk bodies
   (a 500 would mean an unhandled path an attacker could probe).
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from tests.api.test_qa_api import org  # noqa: F401  (fixture)

PUBLIC = {
    ("POST", "/api/v1/auth/login"),
    ("POST", "/api/v1/auth/register"),
    ("POST", "/api/v1/auth/refresh"),
    ("POST", "/api/v1/auth/password/forgot"),
    ("POST", "/api/v1/auth/password/reset"),
    ("GET", "/health/live"),
    ("GET", "/health/ready"),
}
# Ending the caller's own sessions would sign the sweep out half-way.
SKIP_FOR_ROLES = {
    ("POST", "/api/v1/auth/logout"),
    ("POST", "/api/v1/auth/logout-all"),
}


def routes(app: FastAPI) -> list[tuple[str, str]]:
    return sorted(
        (method.upper(), path)
        for path, operations in app.openapi()["paths"].items()
        for method in operations
    )


def fill(path: str) -> str:
    out = path
    while "{" in out:
        start, end = out.index("{"), out.index("}")
        name = out[start + 1 : end]
        out = (
            out[:start]
            + ("greeting" if name == "criterion_key" else str(uuid.uuid4()))
            + out[end + 1 :]
        )
    return out


def test_the_public_list_is_exact(app: FastAPI) -> None:
    published = {
        r for r in routes(app) if "security" not in app.openapi()["paths"][r[1]][r[0].lower()]
    }
    assert published == PUBLIC


async def test_every_other_route_needs_a_token(client: AsyncClient, app: FastAPI) -> None:
    refused = []
    for method, path in routes(app):
        if (method, path) in PUBLIC:
            continue
        r = await client.request(method, fill(path), json={})
        # Logout works from the refresh cookie and is refused first by its CSRF check (403).
        expected = (401, 403) if (method, path) in SKIP_FOR_ROLES else (401,)
        if r.status_code not in expected:
            refused.append((method, path, r.status_code))
    assert refused == []


@pytest.mark.parametrize("who", ["root", "admin", "sup1", "ravi"])
async def test_no_route_crashes_for_any_role(
    client: AsyncClient,
    app: FastAPI,
    org: dict[str, Any],  # noqa: F811
    who: str,
) -> None:
    headers = org[who].headers
    crashed = []
    for method, path in routes(app):
        if (method, path) in PUBLIC | SKIP_FOR_ROLES:
            continue
        for body in ({}, {"name": "x" * 5000, "id": "../../etc/passwd", "status": "<script>"}):
            r = await client.request(method, fill(path), headers=headers, json=body)
            if r.status_code >= 500:
                crashed.append((method, path, r.status_code, r.text[:200]))
    assert crashed == []
