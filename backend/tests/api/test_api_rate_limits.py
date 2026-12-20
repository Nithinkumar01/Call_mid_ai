"""Phase 11: every signed-in request is rate limited per user (and per organization)."""

from __future__ import annotations

import pytest
from httpx import AsyncClient

from app.api import deps
from app.core.config import Settings
from app.core.rate_limit import Limit
from tests.api.conftest import API, register


async def test_signed_in_requests_are_limited_per_user(
    client: AsyncClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    admin = await register(client, settings)
    other = await register(client, settings, org="Other Org", email="admin@other.example.com")
    monkeypatch.setattr(deps, "API_PER_USER", Limit("api_user_test", 3, 60))
    for _ in range(3):
        assert (await client.get(f"{API}/me", headers=admin.headers)).status_code == 200
    r = await client.get(f"{API}/me", headers=admin.headers)
    assert r.status_code == 429
    assert r.json()["error"]["code"] == "rate_limited"
    assert int(r.headers["Retry-After"]) >= 1
    # Another user is unaffected.
    assert (await client.get(f"{API}/me", headers=other.headers)).status_code == 200
