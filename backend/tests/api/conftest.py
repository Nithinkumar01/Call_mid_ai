"""API test fixtures: clean database, clean rate limits, real Mailpit inbox, auth helpers."""

from __future__ import annotations

import asyncio
import re
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from httpx import AsyncClient
from redis.asyncio import Redis

from app.core.config import Settings

API = "/api/v1"
CSRF = {"X-CallMind-CSRF": "1"}
STRONG_PASSWORD = "Correct-Horse-Battery-42"
MAILPIT_URL = "http://localhost:8025"


@pytest.fixture(autouse=True)
async def _api_isolation(migrated_database: None, clean_tables: None, settings: Settings) -> None:
    redis = Redis.from_url(settings.redis_url)
    await redis.flushdb()  # rate-limit counters (test Redis DB only)
    await redis.aclose()


@dataclass
class Account:
    email: str
    password: str
    access_token: str
    refresh_cookie: str
    organization_id: uuid.UUID | None
    user_id: uuid.UUID

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.access_token}"}


def refresh_cookie(response: httpx.Response, settings: Settings) -> str:
    value = response.cookies.get(settings.refresh_cookie_name)
    assert value, f"no refresh cookie in response: {response.headers}"
    return str(value)


async def me(client: AsyncClient, token: str) -> dict[str, Any]:
    response = await client.get(f"{API}/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def register(
    client: AsyncClient, settings: Settings, *, org: str = "Acme BPO", email: str | None = None
) -> Account:
    email = email or f"admin-{uuid.uuid4().hex[:8]}@acme.example.com"
    response = await client.post(
        f"{API}/auth/register",
        json={
            "organization_name": org,
            "industry": "bpo",
            "full_name": "Asha Admin",
            "email": email,
            "password": STRONG_PASSWORD,
            "accept_terms": True,
        },
    )
    assert response.status_code == 201, response.text
    token = response.json()["access_token"]
    profile = await me(client, token)
    return Account(
        email=email,
        password=STRONG_PASSWORD,
        access_token=token,
        refresh_cookie=refresh_cookie(response, settings),
        organization_id=uuid.UUID(profile["organization"]["id"]),
        user_id=uuid.UUID(profile["id"]),
    )


async def login(
    client: AsyncClient, settings: Settings, email: str, password: str = STRONG_PASSWORD
) -> Account:
    response = await client.post(f"{API}/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    token = response.json()["access_token"]
    profile = await me(client, token)
    org = profile["organization"]
    return Account(
        email=email,
        password=password,
        access_token=token,
        refresh_cookie=refresh_cookie(response, settings),
        organization_id=uuid.UUID(org["id"]) if org else None,
        user_id=uuid.UUID(profile["id"]),
    )


class Mailpit:
    """Reads the real development inbox (Mailpit HTTP API)."""

    def __init__(self) -> None:
        self.http = httpx.AsyncClient(base_url=MAILPIT_URL, timeout=5)

    async def clear(self) -> None:
        await self.http.delete("/api/v1/messages")

    async def messages_to(
        self, address: str, *, expect: int = 1, wait: float = 3.0
    ) -> list[dict[str, Any]]:
        deadline = asyncio.get_running_loop().time() + wait
        while True:
            listing = (await self.http.get("/api/v1/messages", params={"limit": 200})).json()
            found = [
                m
                for m in listing.get("messages", [])
                if any(t["Address"].lower() == address.lower() for t in m["To"])
            ]
            if len(found) >= expect or asyncio.get_running_loop().time() > deadline:
                return [(await self.http.get(f"/api/v1/message/{m['ID']}")).json() for m in found]
            await asyncio.sleep(0.1)

    async def token_for(self, address: str, path: str) -> str:
        messages = await self.messages_to(address)
        assert messages, f"no email delivered to {address}"
        match = re.search(rf"{path}\?token=([A-Za-z0-9_\-]+)", messages[0]["Text"])
        assert match, messages[0]["Text"]
        return match.group(1)


@pytest.fixture
async def mailpit() -> AsyncIterator[Mailpit]:
    box = Mailpit()
    await box.clear()
    yield box
    await box.http.aclose()
