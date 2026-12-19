"""Forgot / reset password with real email delivery through Mailpit (AUTH-06)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from httpx import AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.models import PasswordResetToken
from tests.api.conftest import API, STRONG_PASSWORD, Mailpit, login, register

Sessions = async_sessionmaker[AsyncSession]
NEW_PASSWORD = "Brand-New-Secret-77"


async def test_forgot_password_unknown_email_looks_identical_and_sends_nothing(
    client: AsyncClient, mailpit: Mailpit
) -> None:
    r = await client.post(
        f"{API}/auth/password/forgot", json={"email": "ghost@nowhere.example.com"}
    )
    assert r.status_code == 202
    assert "If an account exists" in r.json()["message"]
    assert await mailpit.messages_to("ghost@nowhere.example.com", wait=0.5) == []


async def test_full_reset_flow_via_emailed_link(
    client: AsyncClient, settings: Settings, mailpit: Mailpit
) -> None:
    account = await register(client, settings)
    other_device = await login(client, settings, account.email)

    r = await client.post(f"{API}/auth/password/forgot", json={"email": account.email})
    assert r.status_code == 202

    messages = await mailpit.messages_to(account.email)
    assert len(messages) == 1
    assert messages[0]["Subject"] == "Reset your CallMind AI password"
    assert f"{settings.app_base_url}/reset-password?token=" in messages[0]["Text"]
    token = await mailpit.token_for(account.email, "reset-password")

    r = await client.post(
        f"{API}/auth/password/reset", json={"token": token, "new_password": NEW_PASSWORD}
    )
    assert r.status_code == 204

    # Every existing session is signed out after a reset.
    for acct in (account, other_device):
        assert (await client.get(f"{API}/me", headers=acct.headers)).status_code == 401
    bad = await client.post(
        f"{API}/auth/login", json={"email": account.email, "password": STRONG_PASSWORD}
    )
    assert bad.status_code == 401
    await login(client, settings, account.email, NEW_PASSWORD)

    # Single use.
    again = await client.post(
        f"{API}/auth/password/reset", json={"token": token, "new_password": "Yet-Another-Pass-88"}
    )
    assert again.status_code == 400
    assert again.json()["error"]["code"] == "invalid_token"


async def test_new_request_invalidates_previous_link(
    client: AsyncClient, settings: Settings, mailpit: Mailpit
) -> None:
    account = await register(client, settings)
    await client.post(f"{API}/auth/password/forgot", json={"email": account.email})
    first = await mailpit.token_for(account.email, "reset-password")
    await mailpit.clear()
    await client.post(f"{API}/auth/password/forgot", json={"email": account.email})
    second = await mailpit.token_for(account.email, "reset-password")
    assert first != second
    r = await client.post(
        f"{API}/auth/password/reset", json={"token": first, "new_password": NEW_PASSWORD}
    )
    assert r.status_code == 400
    r = await client.post(
        f"{API}/auth/password/reset", json={"token": second, "new_password": NEW_PASSWORD}
    )
    assert r.status_code == 204


async def test_expired_reset_token_is_rejected(
    client: AsyncClient, settings: Settings, mailpit: Mailpit, owner_sessions: Sessions
) -> None:
    account = await register(client, settings)
    await client.post(f"{API}/auth/password/forgot", json={"email": account.email})
    token = await mailpit.token_for(account.email, "reset-password")
    async with owner_sessions() as s, s.begin():
        await s.execute(
            update(PasswordResetToken).values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
    r = await client.post(
        f"{API}/auth/password/reset", json={"token": token, "new_password": NEW_PASSWORD}
    )
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "invalid_token"


async def test_reset_rejects_weak_password_and_garbage_token(client: AsyncClient) -> None:
    r = await client.post(
        f"{API}/auth/password/reset", json={"token": "x" * 43, "new_password": "short"}
    )
    assert r.status_code == 422
    r = await client.post(
        f"{API}/auth/password/reset", json={"token": "x" * 43, "new_password": NEW_PASSWORD}
    )
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "invalid_token"


async def test_reset_is_rate_limited(client: AsyncClient) -> None:
    statuses = [
        (
            await client.post(f"{API}/auth/password/forgot", json={"email": "victim@x.example.com"})
        ).status_code
        for _ in range(5)
    ]
    assert statuses[:3] == [202, 202, 202]
    assert statuses[-1] == 429
