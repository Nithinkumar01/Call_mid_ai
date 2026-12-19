"""Rate limiter against the real (test-database) Redis."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import pytest
from redis.asyncio import Redis

from app.core.config import Settings
from app.core.errors import RateLimitedError
from app.core.rate_limit import Limit, RateLimiter


@pytest.fixture
async def redis(settings: Settings) -> AsyncIterator[Redis]:
    client = Redis.from_url(settings.redis_url)
    yield client
    await client.aclose()


async def test_allows_up_to_limit_then_429_with_retry_after(redis: Redis) -> None:
    limiter = RateLimiter(redis, prefix=f"t-{uuid.uuid4().hex}")
    limit = Limit("unit", 3, 60)
    for _ in range(3):
        await limiter.hit(limit, "1.2.3.4")
    with pytest.raises(RateLimitedError) as exc:
        await limiter.hit(limit, "1.2.3.4")
    assert exc.value.status_code == 429
    assert 1 <= int(exc.value.headers["Retry-After"]) <= 60
    await limiter.hit(limit, "5.6.7.8")  # identifiers are counted independently


async def test_identifiers_are_hashed_and_keys_expire(redis: Redis) -> None:
    prefix = f"t-{uuid.uuid4().hex}"
    limiter = RateLimiter(redis, prefix=prefix)
    await limiter.hit(Limit("unit", 3, 60), "someone@acme.example.com")
    keys = [k.decode() async for k in redis.scan_iter(f"{prefix}:*")]
    assert len(keys) == 1
    assert "someone" not in keys[0]  # no PII in Redis key names
    assert 0 < await redis.ttl(keys[0]) <= 60


async def test_disabled_limiter_never_blocks(redis: Redis) -> None:
    limiter = RateLimiter(redis, enabled=False)
    for _ in range(10):
        await limiter.hit(Limit("unit", 1, 60), "x")


async def test_fails_open_when_redis_is_unreachable() -> None:
    dead = Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.2)
    try:
        await RateLimiter(dead).hit(Limit("unit", 0, 60), "x")  # would block if counted
    finally:
        await dead.aclose()
