"""Cross-tenant isolation through the HTTP API (SEC-02).

The database layer is covered by tests/db/test_tenant_isolation.py. These tests prove the same
guarantee end-to-end: an admin of organization A, using IDs from organization B, gets the same
404 as for an ID that does not exist, on every route that takes an ID.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from app.core.config import Settings
from tests.api.conftest import API, Account, login, register

# Every API route with a path parameter must appear here with a request that targets it.
ID_ROUTES: dict[tuple[str, str], dict[str, Any]] = {
    ("GET", "/api/v1/users/{user_id}"): {},
    ("PATCH", "/api/v1/users/{user_id}"): {"json": {"full_name": "Hijacked"}},
    ("PUT", "/api/v1/users/{user_id}/roles"): {"json": {"roles": ["agent"]}},
    ("POST", "/api/v1/users/{user_id}/deactivate"): {},
    ("POST", "/api/v1/users/{user_id}/reactivate"): {},
    ("POST", "/api/v1/users/{user_id}/resend-invite"): {},
    ("DELETE", "/api/v1/me/sessions/{session_id}"): {},
}


def test_every_id_route_is_covered(app: FastAPI) -> None:
    # The OpenAPI schema is the public, complete list of routes (included routers too).
    routes = {
        (method.upper(), path)
        for path, operations in app.openapi()["paths"].items()
        if "{" in path
        for method in operations
    }
    assert routes, "route discovery found nothing; the check would pass vacuously"
    assert routes == set(ID_ROUTES), "add new ID routes to ID_ROUTES so isolation is tested"


@pytest.fixture
async def tenants(client: AsyncClient, settings: Settings) -> tuple[Account, Account, str]:
    a = await register(client, settings, org="Org A", email="admin@a.example.com")
    b = await register(client, settings, org="Org B", email="admin@b.example.com")
    r = await client.post(
        f"{API}/users",
        headers=b.headers,
        json={"email": "victim@b.example.com", "full_name": "Victim", "role": "org_admin"},
    )
    assert r.status_code == 201
    return a, b, r.json()["id"]


@pytest.mark.parametrize(("method", "template"), list(ID_ROUTES))
async def test_foreign_ids_are_indistinguishable_from_missing(
    client: AsyncClient,
    settings: Settings,
    tenants: tuple[Account, Account, str],
    method: str,
    template: str,
) -> None:
    a, b, victim_id = tenants
    b_session = (await client.get(f"{API}/me/sessions", headers=b.headers)).json()[0]["id"]
    foreign = {"user_id": victim_id, "session_id": b_session}
    missing = {"user_id": str(uuid.uuid4()), "session_id": str(uuid.uuid4())}
    kwargs = ID_ROUTES[(method, template)]

    r_foreign = await client.request(
        method, template.format(**foreign), headers=a.headers, **kwargs
    )
    r_missing = await client.request(
        method, template.format(**missing), headers=a.headers, **kwargs
    )
    assert r_foreign.status_code == r_missing.status_code == 404
    assert r_foreign.json()["error"]["code"] == r_missing.json()["error"]["code"]

    # Nothing changed on B's side.
    victim = (await client.get(f"{API}/users/{victim_id}", headers=b.headers)).json()
    assert (victim["full_name"], victim["status"], victim["roles"]) == (
        "Victim",
        "invited",
        ["org_admin"],
    )
    assert (await client.get(f"{API}/me", headers=b.headers)).status_code == 200


async def test_listing_and_search_never_cross_tenants(
    client: AsyncClient, tenants: tuple[Account, Account, str]
) -> None:
    a, _, _ = tenants
    listing = (await client.get(f"{API}/users", headers=a.headers)).json()
    assert [u["email"] for u in listing["items"]] == ["admin@a.example.com"]
    search = (await client.get(f"{API}/users", headers=a.headers, params={"q": "victim"})).json()
    assert search["total"] == 0


async def test_same_email_domain_does_not_imply_tenant(
    client: AsyncClient, settings: Settings, tenants: tuple[Account, Account, str]
) -> None:
    """Logging in as B's admin yields B's org in the token, whatever the request claims."""
    _, b, _ = tenants
    again = await login(client, settings, "admin@b.example.com")
    assert again.organization_id == b.organization_id
