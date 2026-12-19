"""Registration and login (AUTH-01, 02, 08, 09; TEN-09)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.models import AuditLog, Organization, Subscription, User
from tests.api.conftest import API, STRONG_PASSWORD, me, register

Sessions = async_sessionmaker[AsyncSession]


async def test_register_creates_org_trial_admin_and_session(
    client: AsyncClient, settings: Settings, owner_sessions: Sessions
) -> None:
    response = await client.post(
        f"{API}/auth/register",
        json={
            "organization_name": "Sunrise Hospital",
            "industry": "healthcare",
            "full_name": "Dr Meera",
            "email": "Meera@Sunrise.Example.com",
            "password": STRONG_PASSWORD,
            "accept_terms": True,
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["token_type"] == "bearer"
    assert 800 < body["expires_in"] <= 900
    assert "refresh" not in response.text  # refresh token only travels in the cookie

    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie
    assert "SameSite=strict" in cookie or "SameSite=Strict" in cookie
    assert "Path=/api/v1/auth" in cookie

    profile = await me(client, body["access_token"])
    assert profile["email"] == "meera@sunrise.example.com"  # normalized
    assert profile["roles"] == ["org_admin"]
    assert profile["data_scope"] == "organization"
    assert "users:manage" in profile["permissions"]
    assert not any(p.startswith("platform:") for p in profile["permissions"])
    assert profile["organization"]["status"] == "trial"
    assert profile["organization"]["industry"] == "healthcare"
    assert profile["subscription"]["plan_code"] == "trial"
    assert profile["subscription"]["limits"]["seats"] == 5

    async with owner_sessions() as s:
        org = await s.scalar(select(Organization).where(Organization.name == "Sunrise Hospital"))
        assert org is not None
        sub = await s.scalar(select(Subscription).where(Subscription.organization_id == org.id))
        assert sub is not None
        assert sub.status == "trialing"
        assert sub.trial_ends_at is not None
        assert sub.trial_ends_at - datetime.now(UTC) > timedelta(days=13)
        actions = set(
            await s.scalars(select(AuditLog.action).where(AuditLog.organization_id == org.id))
        )
        assert actions == {"organization.registered"}


async def test_register_duplicate_email_conflicts_and_leaves_no_orphan_org(
    client: AsyncClient, settings: Settings, owner_sessions: Sessions
) -> None:
    await register(client, settings, org="First", email="dup@x.example.com")
    response = await client.post(
        f"{API}/auth/register",
        json={
            "organization_name": "Second",
            "full_name": "X",
            "email": "DUP@x.example.com",
            "password": STRONG_PASSWORD,
            "accept_terms": True,
        },
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "email_taken"
    async with owner_sessions() as s:
        assert await s.scalar(select(func.count()).select_from(Organization)) == 1


@pytest.mark.parametrize(
    ("override", "field"),
    [
        ({"password": "short"}, "password"),
        ({"password": "password123"}, "password"),
        ({"accept_terms": False}, "accept_terms"),
        ({"email": "not-an-email"}, "email"),
        ({"industry": "casino"}, "industry"),
        ({"unexpected": "field"}, "unexpected"),
    ],
)
async def test_register_validation(
    client: AsyncClient, override: dict[str, Any], field: str
) -> None:
    payload = {
        "organization_name": "Acme",
        "full_name": "A",
        "email": "a@acme.example.com",
        "password": STRONG_PASSWORD,
        "accept_terms": True,
        **override,
    }
    response = await client.post(f"{API}/auth/register", json=payload)
    assert response.status_code == 422
    assert field in response.text
    assert STRONG_PASSWORD not in response.text


async def test_login_success_and_last_login(client: AsyncClient, settings: Settings) -> None:
    account = await register(client, settings)
    response = await client.post(
        f"{API}/auth/login", json={"email": account.email.upper(), "password": STRONG_PASSWORD}
    )
    assert response.status_code == 200
    profile = await me(client, response.json()["access_token"])
    assert profile["last_login_at"] is not None


async def test_wrong_password_and_unknown_email_are_indistinguishable(
    client: AsyncClient, settings: Settings, owner_sessions: Sessions
) -> None:
    account = await register(client, settings)
    wrong = await client.post(
        f"{API}/auth/login", json={"email": account.email, "password": "Nope-nope-12345"}
    )
    unknown = await client.post(
        f"{API}/auth/login",
        json={"email": "ghost@nowhere.example.com", "password": "Nope-nope-12345"},
    )
    assert wrong.status_code == unknown.status_code == 401
    strip = lambda r: {k: v for k, v in r.json()["error"].items() if k != "request_id"}  # noqa: E731
    assert strip(wrong) == strip(unknown)
    assert strip(wrong)["code"] == "invalid_credentials"

    async with owner_sessions() as s:
        anonymous = (
            await s.execute(
                text("SELECT action, metadata FROM audit_logs WHERE organization_id IS NULL")
            )
        ).all()
        tenant = list(
            await s.scalars(
                select(AuditLog.action).where(AuditLog.actor_user_id == account.user_id)
            )
        )
    assert [(a.action, a.metadata["reason"]) for a in anonymous] == [
        ("auth.login_failed", "unknown_account")
    ]
    assert "auth.login_failed" in tenant


async def test_lockout_after_repeated_failures_then_unlock(
    client: AsyncClient,
    settings: Settings,
    owner_sessions: Sessions,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "login_max_failures", 3)
    account = await register(client, settings)
    for _ in range(3):
        r = await client.post(
            f"{API}/auth/login", json={"email": account.email, "password": "Wrong-pass-123"}
        )
        assert r.status_code == 401

    locked = await client.post(
        f"{API}/auth/login", json={"email": account.email, "password": STRONG_PASSWORD}
    )
    assert locked.status_code == 401, "correct password must not work while locked"

    async with owner_sessions() as s, s.begin():
        user = await s.get(User, account.user_id)
        assert user is not None
        assert user.locked_until is not None
        user.locked_until = datetime.now(UTC) - timedelta(seconds=1)  # lock expires

    unlocked = await client.post(
        f"{API}/auth/login", json={"email": account.email, "password": STRONG_PASSWORD}
    )
    assert unlocked.status_code == 200


async def test_login_rate_limit_per_account(client: AsyncClient, settings: Settings) -> None:
    account = await register(client, settings)
    statuses = []
    for _ in range(6):
        r = await client.post(
            f"{API}/auth/login", json={"email": account.email, "password": "Wrong-pass-123"}
        )
        statuses.append(r.status_code)
    assert statuses[-1] == 429
    assert int(r.headers["Retry-After"]) >= 1
    assert r.json()["error"]["code"] == "rate_limited"


@pytest.mark.parametrize("status", ["disabled", "invited"])
async def test_inactive_users_cannot_log_in(
    client: AsyncClient, settings: Settings, owner_sessions: Sessions, status: str
) -> None:
    account = await register(client, settings)
    async with owner_sessions() as s, s.begin():
        await s.execute(
            text("UPDATE users SET status = :s WHERE id = :id"),
            {"s": status, "id": account.user_id},
        )
    r = await client.post(
        f"{API}/auth/login", json={"email": account.email, "password": STRONG_PASSWORD}
    )
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "invalid_credentials"


async def test_suspended_organization_blocks_login_and_existing_tokens(
    client: AsyncClient, settings: Settings, owner_sessions: Sessions
) -> None:
    account = await register(client, settings)
    async with owner_sessions() as s, s.begin():
        await s.execute(
            text("UPDATE organizations SET status = 'suspended' WHERE id = :id"),
            {"id": account.organization_id},
        )
    r = await client.post(
        f"{API}/auth/login", json={"email": account.email, "password": STRONG_PASSWORD}
    )
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "organization_suspended"
    existing = await client.get(f"{API}/me", headers=account.headers)
    assert existing.status_code == 403
