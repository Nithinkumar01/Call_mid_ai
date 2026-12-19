"""Redis client (cache, rate limiting, Celery broker)."""

from __future__ import annotations

from redis.asyncio import Redis

from app.core.config import Settings


def create_redis(settings: Settings) -> Redis:
    return Redis.from_url(
        settings.redis_url,
        decode_responses=True,
        socket_connect_timeout=3,
        socket_timeout=3,
        health_check_interval=30,
    )


async def check_redis(client: Redis) -> None:
    if not await client.ping():
        raise ConnectionError("redis ping failed")
