"""Role-based access: what each system role may do with the Phase 3 endpoints (AUTH-07, AUTH-08)."""

from __future__ import annotations

import pytest
from httpx import AsyncClient

from app.cli import _create_platform_admin
from app.core.config import Settings
from tests.api.conftest import API, STRONG_PASSWORD, Account, Mailpit, login, me, register


async def _member(
    client: AsyncClient, settings: Settings, mailpit: Mailpit, admin: Account, email: str, role: str
) -> tuple[str, Account]:
    r = await client.post(
        f"{API}/users",
        headers=admin.headers,
        json={"email": email, "full_name": role.title(), "role": role},
    )
    assert r.status_code == 201, r.text
    created_id: str = r.json()["id"]
    token = await mailpit.token_for(email, "accept-invite")
    r = await client.post(
        f"{API}/auth/password/reset", json={"token": token, "new_password": STRONG_PASSWORD}
    )
    assert r.status_code == 204
    return created_id, await login(client, settings, email)


@pytest.fixture
async def org(
    client: AsyncClient, settings: Settings, mailpit: Mailpit
) -> dict[str, tuple[str, Account]]:
    admin = await register(client, settings)
    return {
        "admin": (str(admin.user_id), admin),
        "supervisor": await _member(
            client, settings, mailpit, admin, "sup@acme.example.com", "supervisor"
        ),
        "agent": await _member(client, settings, mailpit, admin, "agent@acme.example.com", "agent"),
    }


async def test_agent_has_no_access_to_employee_management(
    client: AsyncClient, org: dict[str, tuple[str, Account]]
) -> None:
    _, agent = org["agent"]
    admin_id, _ = org["admin"]
    for method, path in [
        ("GET", "/users"),
        ("GET", f"/users/{admin_id}"),
        ("POST", f"/users/{admin_id}/deactivate"),
    ]:
        r = await client.request(method, f"{API}{path}", headers=agent.headers)
        assert r.status_code == 403, (method, path)
        assert r.json()["error"]["code"] == "permission_denied"
    # ...but self-service always works.
    assert (await client.get(f"{API}/me", headers=agent.headers)).status_code == 200


async def test_supervisor_reads_within_scope_and_cannot_manage(
    client: AsyncClient, org: dict[str, tuple[str, Account]]
) -> None:
    sup_id, sup = org["supervisor"]
    admin_id, _ = org["admin"]
    agent_id, _ = org["agent"]

    listing = (await client.get(f"{API}/users", headers=sup.headers)).json()
    # Team scope: until teams exist (Phase 4) a supervisor sees only themselves.
    assert [u["id"] for u in listing["items"]] == [sup_id]
    assert (await client.get(f"{API}/users/{sup_id}", headers=sup.headers)).status_code == 200
    assert (await client.get(f"{API}/users/{agent_id}", headers=sup.headers)).status_code == 404

    r = await client.post(
        f"{API}/users",
        headers=sup.headers,
        json={"email": "x@acme.example.com", "full_name": "X", "role": "agent"},
    )
    assert r.status_code == 403
    r = await client.put(
        f"{API}/users/{admin_id}/roles", headers=sup.headers, json={"roles": ["agent"]}
    )
    assert r.status_code == 403


async def test_org_admin_sees_whole_organization(
    client: AsyncClient, org: dict[str, tuple[str, Account]]
) -> None:
    _, admin = org["admin"]
    listing = (await client.get(f"{API}/users", headers=admin.headers)).json()
    assert listing["total"] == 3
    profile = await me(client, admin.access_token)
    assert profile["data_scope"] == "organization"
    assert {"users:read", "users:manage"} <= set(profile["permissions"])
    assert not any(p.startswith("platform:") for p in profile["permissions"])


async def test_platform_admin_is_scoped_to_platform_and_cannot_manage_tenant_users(
    client: AsyncClient, settings: Settings, org: dict[str, tuple[str, Account]]
) -> None:
    assert await _create_platform_admin("root@callmind.example.com", "Root", STRONG_PASSWORD) == 0
    assert (
        await _create_platform_admin("root@callmind.example.com", "Root", STRONG_PASSWORD) == 1
    )  # idempotency guard
    root = await login(client, settings, "root@callmind.example.com")
    assert root.organization_id is None
    profile = await me(client, root.access_token)
    assert profile["data_scope"] == "platform"
    assert profile["organization"] is None
    assert "platform:organizations.manage" in profile["permissions"]
    # Tenant employee management is an org-admin capability; platform tooling comes later.
    assert (await client.get(f"{API}/users", headers=root.headers)).status_code == 403


async def test_create_platform_admin_rejects_weak_password() -> None:
    assert await _create_platform_admin("weak@callmind.example.com", "Weak", "password") == 1
