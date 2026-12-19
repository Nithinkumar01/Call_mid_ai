"""Employee management: invite, accept, seats, edit, deactivate, roles (EMP-01..05, 07)."""

from __future__ import annotations

from typing import Any

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.models import AuditLog, Branch
from tests.api.conftest import API, STRONG_PASSWORD, Account, Mailpit, login, me, register

Sessions = async_sessionmaker[AsyncSession]


async def invite(
    client: AsyncClient, admin: Account, email: str, role: str = "agent", **extra: Any
) -> dict[str, Any]:
    r = await client.post(
        f"{API}/users",
        headers=admin.headers,
        json={
            "email": email,
            "full_name": extra.pop("full_name", "Ravi Kumar"),
            "role": role,
            **extra,
        },
    )
    assert r.status_code == 201, r.text
    body: dict[str, Any] = r.json()
    return body


async def accept(
    client: AsyncClient, mailpit: Mailpit, email: str, password: str = STRONG_PASSWORD
) -> None:
    token = await mailpit.token_for(email, "accept-invite")
    r = await client.post(
        f"{API}/auth/password/reset", json={"token": token, "new_password": password}
    )
    assert r.status_code == 204, r.text


async def test_invite_email_accept_and_login_as_agent(
    client: AsyncClient, settings: Settings, mailpit: Mailpit, owner_sessions: Sessions
) -> None:
    admin = await register(client, settings, org="Acme BPO")
    created = await invite(client, admin, "Ravi@Acme.example.com", employee_code="AG-001")
    assert created["status"] == "invited"
    assert created["email"] == "ravi@acme.example.com"
    assert created["roles"] == ["agent"]

    messages = await mailpit.messages_to("ravi@acme.example.com")
    assert messages[0]["Subject"] == "You've been invited to Acme BPO on CallMind AI"
    assert "Asha Admin invited you" in messages[0]["Text"]

    # An invited user cannot sign in before accepting.
    r = await client.post(
        f"{API}/auth/login", json={"email": "ravi@acme.example.com", "password": STRONG_PASSWORD}
    )
    assert r.status_code == 401

    await accept(client, mailpit, "ravi@acme.example.com")
    agent = await login(client, settings, "ravi@acme.example.com")
    profile = await me(client, agent.access_token)
    assert profile["roles"] == ["agent"]
    assert profile["data_scope"] == "own"
    assert profile["status"] == "active"
    assert "users:read" not in profile["permissions"]

    async with owner_sessions() as s:
        actions = set(
            await s.scalars(select(AuditLog.action).where(AuditLog.resource_id == created["id"]))
        )
    assert {"user.invited", "auth.invitation_accepted", "auth.login_succeeded"} <= actions


async def test_invitation_token_cannot_be_used_twice(
    client: AsyncClient, settings: Settings, mailpit: Mailpit
) -> None:
    admin = await register(client, settings)
    await invite(client, admin, "once@acme.example.com")
    token = await mailpit.token_for("once@acme.example.com", "accept-invite")
    first = await client.post(
        f"{API}/auth/password/reset", json={"token": token, "new_password": STRONG_PASSWORD}
    )
    second = await client.post(
        f"{API}/auth/password/reset", json={"token": token, "new_password": "Other-Strong-Pass-5"}
    )
    assert (first.status_code, second.status_code) == (204, 400)


async def test_seat_limit_from_trial_plan(client: AsyncClient, settings: Settings) -> None:
    admin = await register(client, settings)  # trial plan: 5 seats, the admin uses one
    ids = [(await invite(client, admin, f"u{i}@acme.example.com"))["id"] for i in range(4)]
    r = await client.post(
        f"{API}/users",
        headers=admin.headers,
        json={"email": "u5@acme.example.com", "full_name": "U5", "role": "agent"},
    )
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "seat_limit_reached"

    assert (
        await client.post(f"{API}/users/{ids[0]}/deactivate", headers=admin.headers)
    ).status_code == 200
    await invite(client, admin, "u5@acme.example.com")  # a freed seat can be reused
    r = await client.post(f"{API}/users/{ids[0]}/reactivate", headers=admin.headers)
    assert r.status_code == 409  # ...so reactivating now exceeds the limit


async def test_duplicate_email_and_employee_code(client: AsyncClient, settings: Settings) -> None:
    a = await register(client, settings, org="A")
    b = await register(client, settings, org="B")
    await invite(client, a, "taken@x.example.com", employee_code="E-1")
    r = await client.post(
        f"{API}/users",
        headers=b.headers,
        json={"email": "taken@x.example.com", "full_name": "X", "role": "agent"},
    )
    assert r.json()["error"]["code"] == "email_taken"
    r = await client.post(
        f"{API}/users",
        headers=a.headers,
        json={
            "email": "new@x.example.com",
            "full_name": "X",
            "role": "agent",
            "employee_code": "E-1",
        },
    )
    assert r.json()["error"]["code"] == "employee_code_taken"
    # Same employee code in another organization is fine.
    await invite(client, b, "b-user@x.example.com", employee_code="E-1")


async def test_list_search_filter_and_paginate(client: AsyncClient, settings: Settings) -> None:
    admin = await register(client, settings)
    await invite(
        client, admin, "priya@acme.example.com", full_name="Priya Sharma", employee_code="AG-7"
    )
    await invite(client, admin, "sam@acme.example.com", role="supervisor", full_name="Sam Lee")
    await invite(client, admin, "zed@acme.example.com", full_name="Zed Rao")

    all_users = (await client.get(f"{API}/users", headers=admin.headers)).json()
    assert all_users["total"] == 4
    assert [u["full_name"] for u in all_users["items"]] == [
        "Asha Admin",
        "Priya Sharma",
        "Sam Lee",
        "Zed Rao",
    ]

    search = (await client.get(f"{API}/users", headers=admin.headers, params={"q": "ag-7"})).json()
    assert [u["email"] for u in search["items"]] == ["priya@acme.example.com"]
    sup = (
        await client.get(f"{API}/users", headers=admin.headers, params={"role": "supervisor"})
    ).json()
    assert [u["full_name"] for u in sup["items"]] == ["Sam Lee"]
    invited = (
        await client.get(f"{API}/users", headers=admin.headers, params={"status": "invited"})
    ).json()
    assert invited["total"] == 3
    page2 = (
        await client.get(f"{API}/users", headers=admin.headers, params={"page": 2, "page_size": 3})
    ).json()
    assert (page2["total"], len(page2["items"]), page2["page"]) == (4, 1, 2)
    assert (
        await client.get(f"{API}/users", headers=admin.headers, params={"page_size": 500})
    ).status_code == 422


async def test_update_and_branch_must_belong_to_org(
    client: AsyncClient, settings: Settings, make_branch: Any, owner_sessions: Sessions
) -> None:
    a = await register(client, settings, org="A")
    b = await register(client, settings, org="B")
    user = await invite(client, a, "edit@a.example.com")
    async with owner_sessions() as s:
        from app.models import Organization

        org_a = await s.get(Organization, a.organization_id)
        org_b = await s.get(Organization, b.organization_id)
    branch_a: Branch = await make_branch(org_a, "HYD")
    branch_b: Branch = await make_branch(org_b, "BLR")

    r = await client.patch(
        f"{API}/users/{user['id']}",
        headers=a.headers,
        json={"full_name": "Edited", "branch_id": str(branch_a.id)},
    )
    assert r.status_code == 200
    assert (r.json()["full_name"], r.json()["branch_id"]) == ("Edited", str(branch_a.id))
    r = await client.patch(
        f"{API}/users/{user['id']}", headers=a.headers, json={"branch_id": str(branch_b.id)}
    )
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "invalid_branch"


async def test_deactivate_revokes_access_and_guards(
    client: AsyncClient, settings: Settings, mailpit: Mailpit
) -> None:
    admin = await register(client, settings)
    user = await invite(client, admin, "leaver@acme.example.com")
    await accept(client, mailpit, "leaver@acme.example.com")
    leaver = await login(client, settings, "leaver@acme.example.com")

    r = await client.post(f"{API}/users/{admin.user_id}/deactivate", headers=admin.headers)
    assert r.json()["error"]["code"] == "cannot_deactivate_self"

    r = await client.post(f"{API}/users/{user['id']}/deactivate", headers=admin.headers)
    assert r.status_code == 200
    assert r.json()["status"] == "disabled"
    assert (await client.get(f"{API}/me", headers=leaver.headers)).status_code == 401
    r = await client.post(
        f"{API}/auth/login", json={"email": "leaver@acme.example.com", "password": STRONG_PASSWORD}
    )
    assert r.status_code == 401

    r = await client.post(f"{API}/users/{user['id']}/reactivate", headers=admin.headers)
    assert r.json()["status"] == "active"
    await login(client, settings, "leaver@acme.example.com")


async def test_role_changes_and_last_admin_guard(
    client: AsyncClient, settings: Settings, mailpit: Mailpit
) -> None:
    admin = await register(client, settings)
    other = await invite(client, admin, "second@acme.example.com", role="supervisor")

    r = await client.put(
        f"{API}/users/{admin.user_id}/roles", headers=admin.headers, json={"roles": ["agent"]}
    )
    assert r.json()["error"]["code"] == "cannot_change_own_roles"

    r = await client.put(
        f"{API}/users/{other['id']}/roles", headers=admin.headers, json={"roles": ["org_admin"]}
    )
    assert r.status_code == 200
    assert r.json()["roles"] == ["org_admin"]
    await accept(client, mailpit, "second@acme.example.com")
    second = await login(client, settings, "second@acme.example.com")

    # Two active admins: the second may demote the first...
    r = await client.put(
        f"{API}/users/{admin.user_id}/roles", headers=second.headers, json={"roles": ["supervisor"]}
    )
    assert r.status_code == 200
    # ...but nobody can remove the last remaining admin (the first can't touch their own roles).
    r = await client.post(f"{API}/users/{second.user_id}/deactivate", headers=second.headers)
    assert r.json()["error"]["code"] == "cannot_deactivate_self"

    r = await client.put(
        f"{API}/users/{other['id']}/roles",
        headers=second.headers,
        json={"roles": ["platform_admin"]},
    )
    assert r.status_code == 422  # platform role is never assignable by a tenant


async def test_concurrent_mutual_demotion_never_leaves_org_without_admin(
    client: AsyncClient, settings: Settings, mailpit: Mailpit
) -> None:
    """Race: two admins demote each other at the same moment. Exactly one must win."""
    import asyncio

    first = await register(client, settings)
    created = await invite(client, first, "second@acme.example.com", role="org_admin")
    await accept(client, mailpit, "second@acme.example.com")
    second = await login(client, settings, "second@acme.example.com")

    results = await asyncio.gather(
        client.put(
            f"{API}/users/{created['id']}/roles", headers=first.headers, json={"roles": ["agent"]}
        ),
        client.put(
            f"{API}/users/{first.user_id}/roles", headers=second.headers, json={"roles": ["agent"]}
        ),
    )
    # The loser is refused by the last-admin guard (409) or, if the winner committed before the
    # loser was authenticated, because it is no longer an admin (403). Never both 200.
    statuses = sorted(r.status_code for r in results)
    assert statuses in ([200, 403], [200, 409]), [r.text for r in results]
    loser = next(r for r in results if r.status_code != 200)
    expected = "last_admin" if loser.status_code == 409 else "permission_denied"
    assert loser.json()["error"]["code"] == expected

    survivor = first if results[0].status_code == 200 else second
    listing = (
        await client.get(f"{API}/users", headers=survivor.headers, params={"role": "org_admin"})
    ).json()
    assert listing["total"] == 1


async def test_concurrent_mutual_deactivation_never_leaves_org_without_admin(
    client: AsyncClient, settings: Settings, mailpit: Mailpit
) -> None:
    import asyncio

    first = await register(client, settings)
    created = await invite(client, first, "second@acme.example.com", role="org_admin")
    await accept(client, mailpit, "second@acme.example.com")
    second = await login(client, settings, "second@acme.example.com")

    results = await asyncio.gather(
        client.post(f"{API}/users/{created['id']}/deactivate", headers=first.headers),
        client.post(f"{API}/users/{first.user_id}/deactivate", headers=second.headers),
    )
    # The winner deactivates the other admin, which also revokes the loser's session: the
    # loser is rejected by the last-admin guard (409) or, if the winner committed before the
    # loser authenticated, as signed out (401). Never both 200.
    statuses = sorted(r.status_code for r in results)
    assert statuses in ([200, 401], [200, 409]), [r.text for r in results]


async def test_resend_invite(client: AsyncClient, settings: Settings, mailpit: Mailpit) -> None:
    admin = await register(client, settings)
    user = await invite(client, admin, "slow@acme.example.com")
    r = await client.post(f"{API}/users/{user['id']}/resend-invite", headers=admin.headers)
    assert r.status_code == 204
    assert len(await mailpit.messages_to("slow@acme.example.com", expect=2)) == 2
    r = await client.post(f"{API}/users/{admin.user_id}/resend-invite", headers=admin.headers)
    assert r.json()["error"]["code"] == "not_invited"
