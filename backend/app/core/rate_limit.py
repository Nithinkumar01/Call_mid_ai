"""Redis-backed rate limiting (fixed window, atomic).

Used for authentication endpoints (AUTH-08) and, since Phase 11, for every signed-in request
(per user and per organization) with tighter limits on expensive endpoints. Keys never contain
raw emails: identifiers are hashed so Redis does not accumulate PII.
"""

from __future__ import annotations

import hashlib
import logging
import time
from dataclasses import dataclass

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.errors import RateLimitedError

logger = logging.getLogger(__name__)

# INCR + EXPIRE (only on first hit) in one round trip, atomically.
_HIT_SCRIPT = """
local current = redis.call('INCR', KEYS[1])
if current == 1 then
  redis.call('EXPIRE', KEYS[1], ARGV[1])
end
return {current, redis.call('TTL', KEYS[1])}
"""


@dataclass(frozen=True, slots=True)
class Limit:
    name: str
    max_requests: int
    window_seconds: int


class RateLimiter:
    def __init__(self, redis: Redis, *, enabled: bool = True, prefix: str = "rl") -> None:
        self._redis = redis
        self._enabled = enabled
        self._prefix = prefix

    def _key(self, limit: Limit, identifier: str) -> str:
        digest = hashlib.sha256(identifier.encode()).hexdigest()[:32]
        window = int(time.time()) // limit.window_seconds
        return f"{self._prefix}:{limit.name}:{digest}:{window}"

    async def hit(self, limit: Limit, identifier: str) -> None:
        """Count one request; raise :class:`RateLimitedError` (429) when over the limit."""
        if not self._enabled:
            return
        key = self._key(limit, identifier)
        try:
            count, ttl = await self._redis.eval(_HIT_SCRIPT, 1, key, limit.window_seconds)
        except RedisError:
            # Fail open on a Redis outage so users can still sign in; it is logged and the
            # readiness probe reports Redis as down. Lockout in the DB still protects accounts.
            logger.warning("rate_limit_unavailable", extra={"limit": limit.name})
            return
        if int(count) > limit.max_requests:
            retry_after = max(int(ttl), 1)
            raise RateLimitedError(headers={"Retry-After": str(retry_after)})


# Limits for authentication endpoints.
LOGIN_PER_IP = Limit("login_ip", 20, 60)
LOGIN_PER_ACCOUNT = Limit("login_acct", 5, 60)
REGISTER_PER_IP = Limit("register_ip", 5, 3600)
PASSWORD_RESET_PER_IP = Limit("reset_ip", 5, 900)
PASSWORD_RESET_PER_ACCOUNT = Limit("reset_acct", 3, 900)
REFRESH_PER_IP = Limit("refresh_ip", 60, 60)

# Every signed-in request (checked when the access token is read, before any database work).
API_PER_USER = Limit("api_user", 600, 60)
API_PER_ORGANIZATION = Limit("api_org", 3000, 60)
# Expensive endpoints, per user.
EXPORT_PER_USER = Limit("export_user", 20, 60)
UPLOAD_START_PER_USER = Limit("upload_user", 60, 60)
