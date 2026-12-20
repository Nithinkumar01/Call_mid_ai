"""Cross-tenant isolation through the HTTP API (SEC-02).

The database layer is covered by tests/db/test_tenant_isolation.py. These tests prove the same
guarantee end-to-end: an admin of organization A, using IDs from organization B, gets the same
404 as for an ID that does not exist, on every route that takes an ID.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from app.core.config import Settings
from tests.api.conftest import (
    API,
    Account,
    Mailpit,
    invite_member,
    login,
    register,
    upload_body,
)

# Every tenant API route with a path parameter must appear here with a request that targets it.
ID_ROUTES: dict[tuple[str, str], dict[str, Any]] = {
    ("GET", "/api/v1/users/{user_id}"): {},
    ("PATCH", "/api/v1/users/{user_id}"): {"json": {"full_name": "Hijacked"}},
    ("PUT", "/api/v1/users/{user_id}/roles"): {"json": {"roles": ["agent"]}},
    ("POST", "/api/v1/users/{user_id}/deactivate"): {},
    ("POST", "/api/v1/users/{user_id}/reactivate"): {},
    ("POST", "/api/v1/users/{user_id}/resend-invite"): {},
    ("DELETE", "/api/v1/me/sessions/{session_id}"): {},
    ("GET", "/api/v1/branches/{branch_id}"): {},
    ("PATCH", "/api/v1/branches/{branch_id}"): {"json": {"name": "Hijacked"}},
    ("DELETE", "/api/v1/branches/{branch_id}"): {},
    ("GET", "/api/v1/teams/{team_id}"): {},
    ("PATCH", "/api/v1/teams/{team_id}"): {"json": {"name": "Hijacked"}},
    ("POST", "/api/v1/teams/{team_id}/archive"): {},
    ("POST", "/api/v1/teams/{team_id}/unarchive"): {},
    ("POST", "/api/v1/teams/{team_id}/members"): {
        "json": {"user_id": "{a_user_id}", "role": "supervisor"}
    },
    ("DELETE", "/api/v1/teams/{team_id}/members/{user_id}"): {},
    ("GET", "/api/v1/calls/{call_id}"): {},
    ("POST", "/api/v1/calls/{call_id}/upload/complete"): {},
    ("POST", "/api/v1/calls/{call_id}/upload/cancel"): {},
    ("POST", "/api/v1/calls/{call_id}/recording/playback"): {},
    ("DELETE", "/api/v1/calls/{call_id}"): {},
    ("GET", "/api/v1/calls/{call_id}/transcript"): {},
    ("GET", "/api/v1/calls/{call_id}/insights"): {},
    ("POST", "/api/v1/calls/{call_id}/analysis/retry"): {},
    ("POST", "/api/v1/calls/{call_id}/transcription/retry"): {},
}
# Platform routes take an organization id by design; tenants are refused outright (403).
PLATFORM_ROUTES: dict[tuple[str, str], dict[str, Any]] = {
    ("GET", "/api/v1/platform/organizations/{organization_id}"): {},
    ("POST", "/api/v1/platform/organizations/{organization_id}/suspend"): {
        "json": {"reason": "Hostile takeover"}
    },
    ("POST", "/api/v1/platform/organizations/{organization_id}/reactivate"): {},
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
    assert routes == set(ID_ROUTES) | set(PLATFORM_ROUTES), (
        "add new ID routes to ID_ROUTES so isolation is tested"
    )


@dataclass
class Tenants:
    a: Account
    b: Account
    victim_id: str
    branch_id: str
    team_id: str
    agent_id: str
    call_id: str


@pytest.fixture
async def tenants(
    client: AsyncClient, settings: Settings, mailpit: Mailpit, storage: object
) -> Tenants:
    a = await register(client, settings, org="Org A", email="admin@a.example.com")
    b = await register(client, settings, org="Org B", email="admin@b.example.com")
    r = await client.post(
        f"{API}/users",
        headers=b.headers,
        json={"email": "victim@b.example.com", "full_name": "Victim", "role": "org_admin"},
    )
    assert r.status_code == 201
    victim_id = r.json()["id"]
    branch = await client.post(
        f"{API}/branches", headers=b.headers, json={"name": "B Branch", "code": "BB"}
    )
    team = await client.post(
        f"{API}/teams",
        headers=b.headers,
        json={"name": "B Team", "branch_id": branch.json()["id"]},
    )
    member = await client.post(
        f"{API}/teams/{team.json()['id']}/members",
        headers=b.headers,
        json={"user_id": victim_id, "role": "supervisor"},
    )
    assert (branch.status_code, team.status_code, member.status_code) == (201, 201, 200)
    agent_id, _ = await invite_member(client, settings, mailpit, b, "agent@b.example.com")
    call = await client.post(
        f"{API}/calls/uploads", headers=b.headers, json=upload_body(agent_id, b"x" * 100)
    )
    assert call.status_code == 201, call.text
    return Tenants(
        a, b, victim_id, branch.json()["id"], team.json()["id"], agent_id, call.json()["call_id"]
    )


def _fill(kwargs: dict[str, Any], a_user_id: str) -> dict[str, Any]:
    if "json" not in kwargs:
        return kwargs
    body = {k: (a_user_id if v == "{a_user_id}" else v) for k, v in kwargs["json"].items()}
    return {**kwargs, "json": body}


async def _b_unchanged(client: AsyncClient, t: Tenants) -> None:
    b = t.b.headers
    victim = (await client.get(f"{API}/users/{t.victim_id}", headers=b)).json()
    assert (victim["full_name"], victim["status"], victim["roles"]) == (
        "Victim",
        "invited",
        ["org_admin"],
    )
    branch = (await client.get(f"{API}/branches/{t.branch_id}", headers=b)).json()
    assert branch["name"] == "B Branch"
    team = (await client.get(f"{API}/teams/{t.team_id}", headers=b)).json()
    assert (team["name"], team["archived_at"]) == ("B Team", None)
    assert [s["user_id"] for s in team["supervisors"]] == [t.victim_id]
    assert (await client.get(f"{API}/me", headers=b)).status_code == 200
    org = (await client.get(f"{API}/organization", headers=b)).json()
    assert org["status"] == "trial"
    call = (await client.get(f"{API}/calls/{t.call_id}", headers=b)).json()
    assert call["status"] == "uploading"  # not completed, cancelled or deleted by A


@pytest.mark.parametrize(("method", "template"), list(ID_ROUTES))
async def test_foreign_ids_are_indistinguishable_from_missing(
    client: AsyncClient, tenants: Tenants, method: str, template: str
) -> None:
    t = tenants
    b_session = (await client.get(f"{API}/me/sessions", headers=t.b.headers)).json()[0]["id"]
    foreign = {
        "user_id": t.victim_id,
        "session_id": b_session,
        "branch_id": t.branch_id,
        "team_id": t.team_id,
        "call_id": t.call_id,
    }
    missing = {key: str(uuid.uuid4()) for key in foreign}
    kwargs = _fill(ID_ROUTES[(method, template)], str(t.a.user_id))

    r_foreign = await client.request(
        method, template.format(**foreign), headers=t.a.headers, **kwargs
    )
    r_missing = await client.request(
        method, template.format(**missing), headers=t.a.headers, **kwargs
    )
    assert r_foreign.status_code == r_missing.status_code == 404, r_foreign.text
    assert r_foreign.json()["error"]["code"] == r_missing.json()["error"]["code"]
    await _b_unchanged(client, t)


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", "/api/v1/platform/ai/transcription", None),
        ("PUT", "/api/v1/platform/ai/transcription", {"profiles": [], "active_profile": None}),
        (
            "POST",
            "/api/v1/platform/ai/transcription/test",
            {"profile": {"name": "x", "label": "x", "provider": "test"}},
        ),
        ("GET", "/api/v1/platform/ai/analysis", None),
        ("PUT", "/api/v1/platform/ai/analysis", {"profiles": [], "active_profile": None}),
        (
            "POST",
            "/api/v1/platform/ai/analysis/test",
            {"profile": {"name": "x", "label": "x", "provider": "test"}},
        ),
    ],
)
async def test_tenants_cannot_change_ai_settings(
    client: AsyncClient, tenants: Tenants, method: str, path: str, body: Any
) -> None:
    for account in (tenants.a, tenants.b):
        r = await client.request(method, path, headers=account.headers, json=body)
        assert r.status_code == 403


@pytest.mark.parametrize(("method", "template"), list(PLATFORM_ROUTES))
async def test_tenants_cannot_use_platform_routes(
    client: AsyncClient, tenants: Tenants, method: str, template: str
) -> None:
    t = tenants
    url = template.format(organization_id=t.b.organization_id)
    r = await client.request(
        method, url, headers=t.a.headers, **PLATFORM_ROUTES[(method, template)]
    )
    assert r.status_code == 403
    await _b_unchanged(client, t)


async def test_foreign_ids_inside_request_bodies_are_rejected(
    client: AsyncClient, tenants: Tenants
) -> None:
    """IDs of another tenant in a body (branch, team, user) are treated as nonexistent."""
    t = tenants
    a = t.a.headers
    r = await client.post(
        f"{API}/users",
        headers=a,
        json={"email": "n@a.example.com", "full_name": "N", "role": "agent", "team_id": t.team_id},
    )
    assert r.json()["error"]["code"] == "invalid_team"
    r = await client.post(
        f"{API}/users",
        headers=a,
        json={
            "email": "n@a.example.com",
            "full_name": "N",
            "role": "agent",
            "branch_id": t.branch_id,
        },
    )
    assert r.json()["error"]["code"] == "invalid_branch"
    r = await client.patch(f"{API}/users/{t.a.user_id}", headers=a, json={"branch_id": t.branch_id})
    assert r.json()["error"]["code"] == "invalid_branch"
    r = await client.post(f"{API}/teams", headers=a, json={"name": "X", "branch_id": t.branch_id})
    assert r.json()["error"]["code"] == "invalid_branch"
    own_team = (await client.post(f"{API}/teams", headers=a, json={"name": "A Team"})).json()
    r = await client.post(
        f"{API}/teams/{own_team['id']}/members",
        headers=a,
        json={"user_id": t.victim_id, "role": "supervisor"},
    )
    assert r.json()["error"]["code"] == "invalid_user"
    r = await client.post(
        f"{API}/calls/uploads", headers=a, json=upload_body(t.agent_id, b"x" * 100)
    )
    assert r.json()["error"]["code"] == "invalid_agent"
    # Filters with foreign ids simply match nothing.
    for path, params in (
        ("/calls", {"agent_id": t.agent_id}),
        ("/calls", {"team_id": t.team_id}),
        ("/users", {"team_id": t.team_id}),
        ("/users", {"branch_id": t.branch_id}),
        ("/teams", {"branch_id": t.branch_id}),
    ):
        assert (await client.get(f"{API}{path}", headers=a, params=params)).json()["total"] == 0
    await _b_unchanged(client, t)


async def test_listing_and_search_never_cross_tenants(
    client: AsyncClient, tenants: Tenants
) -> None:
    a = tenants.a
    listing = (await client.get(f"{API}/users", headers=a.headers)).json()
    assert [u["email"] for u in listing["items"]] == ["admin@a.example.com"]
    search = (await client.get(f"{API}/users", headers=a.headers, params={"q": "victim"})).json()
    assert search["total"] == 0
    for path in ("/branches", "/teams", "/calls"):
        assert (await client.get(f"{API}{path}", headers=a.headers)).json()["total"] == 0
    for status in ("archived", "all"):
        teams = await client.get(f"{API}/teams", headers=a.headers, params={"status": status})
        assert teams.json()["total"] == 0
    assert (await client.get(f"{API}/organization", headers=a.headers)).json()["name"] == "Org A"


async def test_same_email_domain_does_not_imply_tenant(
    client: AsyncClient, settings: Settings, tenants: Tenants
) -> None:
    """Logging in as B's admin yields B's org in the token, whatever the request claims."""
    b = tenants.b
    again = await login(client, settings, "admin@b.example.com")
    assert again.organization_id == b.organization_id
