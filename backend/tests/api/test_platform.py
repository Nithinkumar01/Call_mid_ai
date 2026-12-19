"""Platform super admin: organization list, suspend, reactivate (ORG-04, ORG-06, PLT-01, TEN-09)."""

from __future__ import annotations

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.cli import _create_platform_admin
from app.core.config import Settings
from app.models import AuditLog
from tests.api.conftest import (
    API,
    CSRF,
    STRONG_PASSWORD,
    Account,
    Mailpit,
    invite_member,
    login,
    register,
)

Sessions = async_sessionmaker[AsyncSession]


async def _root(client: AsyncClient, settings: Settings) -> Account:
    assert await _create_platform_admin("root@callmind.example.com", "Root", STRONG_PASSWORD) == 0
    return await login(client, settings, "root@callmind.example.com")


async def test_organization_list_with_plan_seats_and_activity(
    client: AsyncClient, settings: Settings, mailpit: Mailpit
) -> None:
    acme = await register(client, settings, org="Acme BPO")
    await invite_member(client, settings, mailpit, acme, "agent@acme.example.com")
    await register(client, settings, org="Zen Support")
    root = await _root(client, settings)

    listing = (await client.get(f"{API}/platform/organizations", headers=root.headers)).json()
    assert listing["total"] == 2
    by_name = {o["name"]: o for o in listing["items"]}
    assert [o["name"] for o in listing["items"]] == ["Zen Support", "Acme BPO"]  # newest first
    acme_row = by_name["Acme BPO"]
    assert (acme_row["plan_code"], acme_row["subscription_status"], acme_row["status"]) == (
        "trial",
        "trialing",
        "trial",
    )
    assert (acme_row["seats_used"], acme_row["seat_limit"]) == (2, 5)
    assert acme_row["last_activity_at"] is not None

    search = (
        await client.get(f"{API}/platform/organizations", headers=root.headers, params={"q": "zen"})
    ).json()
    assert [o["name"] for o in search["items"]] == ["Zen Support"]
    one = await client.get(
        f"{API}/platform/organizations/{acme.organization_id}", headers=root.headers
    )
    assert one.json()["slug"].startswith("acme-bpo")


async def test_suspend_blocks_everyone_immediately_and_reactivate_restores(
    client: AsyncClient, settings: Settings, mailpit: Mailpit, owner_sessions: Sessions
) -> None:
    acme = await register(client, settings, org="Acme BPO")
    _, agent = await invite_member(client, settings, mailpit, acme, "agent@acme.example.com")
    other = await register(client, settings, org="Unaffected Co")
    root = await _root(client, settings)
    org_url = f"{API}/platform/organizations/{acme.organization_id}"

    r = await client.post(
        f"{org_url}/suspend", headers=root.headers, json={"reason": "Unpaid invoice"}
    )
    assert r.status_code == 200, r.text
    assert (r.json()["status"], r.json()["suspended_reason"]) == ("suspended", "Unpaid invoice")

    # Existing access tokens stop working at once, refresh fails, and new sign-ins are refused.
    for account in (acme, agent):
        assert (await client.get(f"{API}/me", headers=account.headers)).status_code in (401, 403)
        client.cookies.clear()
        client.cookies.set(settings.refresh_cookie_name, account.refresh_cookie)
        assert (await client.post(f"{API}/auth/refresh", headers=CSRF)).status_code == 401
    client.cookies.clear()
    r = await client.post(
        f"{API}/auth/login", json={"email": acme.email, "password": STRONG_PASSWORD}
    )
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "organization_suspended"
    # Other organizations are untouched.
    assert (await client.get(f"{API}/me", headers=other.headers)).status_code == 200

    again = await client.post(f"{org_url}/suspend", headers=root.headers, json={"reason": "again"})
    assert again.json()["error"]["code"] == "already_suspended"

    r = await client.post(f"{org_url}/reactivate", headers=root.headers)
    assert r.json()["status"] == "trial"  # back to the state of its live subscription
    assert r.json()["suspended_at"] is None
    await login(client, settings, acme.email)  # data was kept; sign-in works again
    assert (await client.post(f"{org_url}/reactivate", headers=root.headers)).json()["error"][
        "code"
    ] == "not_suspended"

    async with owner_sessions() as s:
        logs = {
            log.action: log
            for log in await s.scalars(
                select(AuditLog).where(AuditLog.organization_id == acme.organization_id)
            )
        }
    assert logs["organization.suspended"].actor_user_id == root.user_id
    assert logs["organization.suspended"].details["sessions_revoked"] >= 2
    assert "organization.reactivated" in logs


async def test_only_platform_admins_reach_platform_endpoints(
    client: AsyncClient, settings: Settings
) -> None:
    acme = await register(client, settings)
    url = f"{API}/platform/organizations"
    assert (await client.get(url, headers=acme.headers)).status_code == 403
    r = await client.post(
        f"{url}/{acme.organization_id}/suspend", headers=acme.headers, json={"reason": "x" * 5}
    )
    assert r.status_code == 403
    root = await _root(client, settings)
    r = await client.post(
        f"{url}/{acme.organization_id}/suspend", headers=root.headers, json={"reason": ""}
    )
    assert r.status_code == 422  # a reason is required
    # Platform admins don't manage tenant settings through tenant endpoints.
    assert (await client.get(f"{API}/organization", headers=root.headers)).status_code == 403
    assert (await client.get(f"{API}/teams", headers=root.headers)).status_code == 403
