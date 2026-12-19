"""Cryptographic primitives: password hashing, opaque tokens and signed access tokens.

* Passwords: Argon2id (``argon2-cffi``). Hashing is CPU/memory heavy, so it runs in a worker
  thread to keep the event loop responsive.
* Refresh / reset / invite tokens: 256-bit random values. Only their SHA-256 is stored, so a
  database leak does not yield usable tokens.
* Access tokens: short-lived HS256 JWTs carrying the user, organization and session id.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.config import Settings

ACCESS_TOKEN_TYPE = "access"  # noqa: S105 - a claim value, not a secret
_JWT_ALGORITHM = "HS256"


# --- Passwords ---------------------------------------------------------------------------------


@lru_cache(maxsize=4)
def _hasher(memory_kib: int, time_cost: int, parallelism: int) -> PasswordHasher:
    return PasswordHasher(memory_cost=memory_kib, time_cost=time_cost, parallelism=parallelism)


def password_hasher(settings: Settings) -> PasswordHasher:
    return _hasher(
        settings.argon2_memory_kib, settings.argon2_time_cost, settings.argon2_parallelism
    )


async def hash_password(password: str, settings: Settings) -> str:
    return await asyncio.to_thread(password_hasher(settings).hash, password)


@dataclass(frozen=True, slots=True)
class PasswordCheck:
    valid: bool
    needs_rehash: bool = False


async def verify_password(
    password: str, password_hash: str | None, settings: Settings
) -> PasswordCheck:
    """Verify in constant-ish time. With no stored hash, a dummy hash is still verified so that
    "unknown user" and "wrong password" take the same time (prevents account enumeration)."""
    hasher = password_hasher(settings)
    target = password_hash or _dummy_hash(settings)

    def _verify() -> PasswordCheck:
        try:
            hasher.verify(target, password)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return PasswordCheck(valid=False)
        if password_hash is None:
            return PasswordCheck(valid=False)
        return PasswordCheck(valid=True, needs_rehash=hasher.check_needs_rehash(password_hash))

    return await asyncio.to_thread(_verify)


@lru_cache(maxsize=4)
def _dummy_hash_for(memory_kib: int, time_cost: int, parallelism: int) -> str:
    return _hasher(memory_kib, time_cost, parallelism).hash(secrets.token_urlsafe(16))


def _dummy_hash(settings: Settings) -> str:
    return _dummy_hash_for(
        settings.argon2_memory_kib, settings.argon2_time_cost, settings.argon2_parallelism
    )


# Small deny-list of the most common passwords (full breach-list checks are planned, P1).
_COMMON_PASSWORDS = frozenset(
    {
        "password", "password1", "password123", "1234567890", "12345678910", "qwertyuiop",
        "iloveyou123", "welcome123", "admin12345", "letmein123", "changeme123", "callmind123",
        "passw0rd123", "abcdefghij", "0123456789", "india12345", "qwerty12345",
    }
)  # fmt: skip

PASSWORD_MIN_LENGTH = 10
PASSWORD_MAX_LENGTH = 128  # bounds hashing cost (DoS protection)


def password_policy_errors(password: str, *, email: str | None = None) -> list[str]:
    errors: list[str] = []
    if len(password) < PASSWORD_MIN_LENGTH:
        errors.append(f"must be at least {PASSWORD_MIN_LENGTH} characters")
    if len(password) > PASSWORD_MAX_LENGTH:
        errors.append(f"must be at most {PASSWORD_MAX_LENGTH} characters")
    if password.lower() in _COMMON_PASSWORDS:
        errors.append("is too common")
    if len(set(password)) < 4:
        errors.append("must contain more distinct characters")
    if (
        email
        and email.split("@", 1)[0].lower() in password.lower()
        and len(email.split("@")[0]) >= 4
    ):
        errors.append("must not contain your email address")
    return errors


# --- Opaque tokens -----------------------------------------------------------------------------


def generate_token() -> str:
    """256-bit URL-safe random token (refresh, reset, invite)."""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def tokens_equal(a: str, b: str) -> bool:
    return hmac.compare_digest(a, b)


# --- Access tokens (JWT) -----------------------------------------------------------------------


class InvalidTokenError(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason  # "expired" | "invalid"


@dataclass(frozen=True, slots=True)
class AccessTokenClaims:
    user_id: uuid.UUID
    organization_id: uuid.UUID | None
    session_id: uuid.UUID
    is_platform_admin: bool
    expires_at: datetime


def create_access_token(
    settings: Settings,
    *,
    user_id: uuid.UUID,
    organization_id: uuid.UUID | None,
    session_id: uuid.UUID,
    is_platform_admin: bool,
    now: datetime | None = None,
) -> tuple[str, datetime]:
    issued = now or datetime.now(UTC)
    expires = issued + timedelta(minutes=settings.access_token_ttl_minutes)
    payload: dict[str, Any] = {
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "sub": str(user_id),
        "org": str(organization_id) if organization_id else None,
        "sid": str(session_id),
        "pa": is_platform_admin,
        "typ": ACCESS_TOKEN_TYPE,
        "iat": int(issued.timestamp()),
        "exp": int(expires.timestamp()),
        "jti": uuid.uuid4().hex,
    }
    token = jwt.encode(payload, settings.secret_key.get_secret_value(), algorithm=_JWT_ALGORITHM)
    return token, expires


def decode_access_token(token: str, settings: Settings) -> AccessTokenClaims:
    try:
        payload = jwt.decode(
            token,
            settings.secret_key.get_secret_value(),
            algorithms=[_JWT_ALGORITHM],  # never trust the token's own "alg" header
            audience=settings.jwt_audience,
            issuer=settings.jwt_issuer,
            leeway=10,
            options={"require": ["exp", "iat", "sub", "sid", "typ", "iss", "aud"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise InvalidTokenError("expired") from exc
    except jwt.PyJWTError as exc:
        raise InvalidTokenError("invalid") from exc

    if payload.get("typ") != ACCESS_TOKEN_TYPE:
        raise InvalidTokenError("invalid")
    try:
        org = payload.get("org")
        return AccessTokenClaims(
            user_id=uuid.UUID(payload["sub"]),
            organization_id=uuid.UUID(org) if org else None,
            session_id=uuid.UUID(payload["sid"]),
            is_platform_admin=bool(payload.get("pa", False)),
            expires_at=datetime.fromtimestamp(payload["exp"], tz=UTC),
        )
    except (ValueError, TypeError, KeyError) as exc:
        raise InvalidTokenError("invalid") from exc
