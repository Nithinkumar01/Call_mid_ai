"""Access tokens, refresh rotation with reuse detection, logout, sessions (AUTH-03..05, 10)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import jwt
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.security import create_access_token
from app.models import AuditLog, UserSession
from tests.api.conftest import API, CSRF, STRONG_PASSWORD, login, register

Sessions = async_sessionmaker[AsyncSession]


async def _refresh(
    client: AsyncClient, settings: Settings, cookie: str, headers: dict[str, str] | None = None
):  # type: ignore[no-untyped-def]
    client.cookies.clear()
    client.cookies.set(settings.refresh_cookie_name, cookie)
    return await client.post(f"{API}/auth/refresh", headers=CSRF if headers is None else headers)


async def test_missing_and_malformed_tokens(client: AsyncClient) -> None:
    r = await client.get(f"{API}/me")
    assert r.status_code == 401
    assert r.headers["WWW-Authenticate"] == "Bearer"
    r = await client.get(f"{API}/me", headers={"Authorization": "Bearer not.a.jwt"})
    assert r.json()["error"]["code"] == "invalid_token"
    r = await client.get(f"{API}/me", headers={"Authorization": "Basic dXNlcjpwdw=="})
    assert r.status_code == 401


async def test_expired_forged_and_alg_none_tokens_are_rejected(
    client: AsyncClient, settings: Settings
) -> None:
    account = await register(client, settings)
    claims = jwt.decode(account.access_token, options={"verify_signature": False})

    expired, _ = create_access_token(
        settings,
        user_id=account.user_id,
        organization_id=account.organization_id,
        session_id=uuid.UUID(claims["sid"]),
        is_platform_admin=False,
        now=datetime.now(UTC) - timedelta(hours=1),
    )
    r = await client.get(f"{API}/me", headers={"Authorization": f"Bearer {expired}"})
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "token_expired"

    forged = jwt.encode(claims, "x" * 48, algorithm="HS256")
    r = await client.get(f"{API}/me", headers={"Authorization": f"Bearer {forged}"})
    assert r.json()["error"]["code"] == "invalid_token"

    unsigned = jwt.encode(claims, key=None, algorithm="none")  # type: ignore[arg-type]
    r = await client.get(f"{API}/me", headers={"Authorization": f"Bearer {unsigned}"})
    assert r.json()["error"]["code"] == "invalid_token"


async def test_token_with_tampered_org_claim_is_rejected(
    client: AsyncClient, settings: Settings
) -> None:
    """Even a validly signed token (e.g. after a key leak or a bug) can't hop tenants: the user
    and session are looked up under the claimed tenant's RLS context and don't exist there."""
    a = await register(client, settings, org="A")
    b = await register(client, settings, org="B")
    claims = jwt.decode(a.access_token, options={"verify_signature": False})
    hopped, _ = create_access_token(
        settings,
        user_id=a.user_id,
        organization_id=b.organization_id,
        session_id=uuid.UUID(claims["sid"]),
        is_platform_admin=False,
    )
    r = await client.get(f"{API}/me", headers={"Authorization": f"Bearer {hopped}"})
    assert r.status_code == 401


async def test_refresh_rotates_and_reuse_revokes_the_whole_family(
    client: AsyncClient, settings: Settings, owner_sessions: Sessions
) -> None:
    account = await register(client, settings)

    first = await _refresh(client, settings, account.refresh_cookie)
    assert first.status_code == 200, first.text
    rotated_cookie = first.cookies.get(settings.refresh_cookie_name)
    assert rotated_cookie
    assert rotated_cookie != account.refresh_cookie
    new_access = {"Authorization": f"Bearer {first.json()['access_token']}"}
    assert (await client.get(f"{API}/me", headers=new_access)).status_code == 200
    # The access token of the rotated session is no longer valid.
    assert (await client.get(f"{API}/me", headers=account.headers)).status_code == 401

    # An attacker replays the old (already rotated) refresh token...
    replay = await _refresh(client, settings, account.refresh_cookie)
    assert replay.status_code == 401
    assert replay.json()["error"]["code"] == "session_revoked"

    # ...which revokes the legitimate holder's newer session too.
    assert (await _refresh(client, settings, str(rotated_cookie))).status_code == 401
    assert (await client.get(f"{API}/me", headers=new_access)).status_code == 401

    async with owner_sessions() as s:
        reasons = sorted(
            set(
                await s.scalars(
                    select(UserSession.revoked_reason).where(UserSession.user_id == account.user_id)
                )
            )
        )
        assert "reuse_detected" in reasons
        assert await s.scalar(
            select(AuditLog.id).where(AuditLog.action == "auth.refresh_token_reuse")
        )


async def test_refresh_requires_csrf_header_and_a_cookie(
    client: AsyncClient, settings: Settings
) -> None:
    account = await register(client, settings)
    r = await _refresh(client, settings, account.refresh_cookie, headers={})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "csrf_failed"
    client.cookies.clear()
    r = await client.post(f"{API}/auth/refresh", headers=CSRF)
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "session_missing"
    r = await _refresh(client, settings, "totally-made-up-token-value-123")
    assert r.json()["error"]["code"] == "session_invalid"


async def test_expired_refresh_token(
    client: AsyncClient, settings: Settings, owner_sessions: Sessions
) -> None:
    account = await register(client, settings)
    async with owner_sessions() as s, s.begin():
        for row in await s.scalars(
            select(UserSession).where(UserSession.user_id == account.user_id)
        ):
            row.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    r = await _refresh(client, settings, account.refresh_cookie)
    assert r.json()["error"]["code"] == "session_expired"


async def test_logout_revokes_session_immediately(client: AsyncClient, settings: Settings) -> None:
    account = await register(client, settings)
    client.cookies.clear()
    client.cookies.set(settings.refresh_cookie_name, account.refresh_cookie)
    r = await client.post(f"{API}/auth/logout", headers={**CSRF, **account.headers})
    assert r.status_code == 204
    assert (
        'callmind_refresh=""' in r.headers["set-cookie"] or "Max-Age=0" in r.headers["set-cookie"]
    )
    me_after = await client.get(f"{API}/me", headers=account.headers)
    assert me_after.status_code == 401
    assert me_after.json()["error"]["code"] == "session_revoked"
    assert (await _refresh(client, settings, account.refresh_cookie)).status_code == 401
    # Idempotent: logging out again is fine.
    client.cookies.clear()
    assert (await client.post(f"{API}/auth/logout", headers=CSRF)).status_code == 204


async def test_logout_all_and_session_management(client: AsyncClient, settings: Settings) -> None:
    account = await register(client, settings)
    laptop = await login(client, settings, account.email)
    phone = await login(client, settings, account.email)

    sessions = (await client.get(f"{API}/me/sessions", headers=laptop.headers)).json()
    assert len(sessions) == 3
    assert sum(s["current"] for s in sessions) == 1

    # Revoke the phone session from the laptop.
    phone_session = jwt.decode(phone.access_token, options={"verify_signature": False})["sid"]
    assert (
        await client.delete(f"{API}/me/sessions/{phone_session}", headers=laptop.headers)
    ).status_code == 204
    assert (await client.get(f"{API}/me", headers=phone.headers)).status_code == 401
    assert (
        await client.delete(f"{API}/me/sessions/{uuid.uuid4()}", headers=laptop.headers)
    ).status_code == 404

    client.cookies.clear()
    assert (await client.post(f"{API}/auth/logout-all", headers=laptop.headers)).status_code == 204
    for acct in (account, laptop):
        assert (await client.get(f"{API}/me", headers=acct.headers)).status_code == 401


async def test_change_password_keeps_current_session_only(
    client: AsyncClient, settings: Settings
) -> None:
    account = await register(client, settings)
    other = await login(client, settings, account.email)

    wrong = await client.post(
        f"{API}/me/password",
        headers=account.headers,
        json={"current_password": "Not-my-password-1", "new_password": "Another-Strong-Pass-9"},
    )
    assert wrong.status_code == 400
    assert wrong.json()["error"]["code"] == "invalid_current_password"

    ok = await client.post(
        f"{API}/me/password",
        headers=account.headers,
        json={"current_password": STRONG_PASSWORD, "new_password": "Another-Strong-Pass-9"},
    )
    assert ok.status_code == 204
    assert (await client.get(f"{API}/me", headers=account.headers)).status_code == 200
    assert (await client.get(f"{API}/me", headers=other.headers)).status_code == 401
    await login(client, settings, account.email, "Another-Strong-Pass-9")


async def test_update_own_profile(client: AsyncClient, settings: Settings) -> None:
    account = await register(client, settings)
    r = await client.patch(
        f"{API}/me",
        headers=account.headers,
        json={"full_name": "Asha K", "phone": "+91 98765 43210"},
    )
    assert r.status_code == 200
    assert r.json()["full_name"] == "Asha K"
    assert r.json()["phone"] == "+91 98765 43210"
    r = await client.patch(
        f"{API}/me", headers=account.headers, json={"email": "new@x.example.com"}
    )
    assert r.status_code == 422  # email cannot be changed here
