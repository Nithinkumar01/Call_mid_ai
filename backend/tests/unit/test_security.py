"""Password hashing, password policy, opaque tokens and access-token JWTs."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.core.config import Settings
from app.core.permissions import SystemRole
from app.core.principal import DataScope, Principal, scope_for_roles
from app.core.security import (
    InvalidTokenError,
    create_access_token,
    decode_access_token,
    generate_token,
    hash_password,
    hash_token,
    password_policy_errors,
    tokens_equal,
    verify_password,
)


async def test_hash_and_verify(settings: Settings) -> None:
    hashed = await hash_password("Correct-Horse-Battery-42", settings)
    assert hashed.startswith("$argon2id$")
    assert "Correct-Horse" not in hashed
    assert (await verify_password("Correct-Horse-Battery-42", hashed, settings)).valid
    assert not (await verify_password("correct-horse-battery-42", hashed, settings)).valid
    assert await hash_password("Correct-Horse-Battery-42", settings) != hashed  # salted


async def test_verify_without_hash_is_false_not_error(settings: Settings) -> None:
    """Unknown accounts still run a verify (timing equalization) and simply fail."""
    assert not (await verify_password("anything-at-all", None, settings)).valid


async def test_weaker_parameters_trigger_rehash(settings: Settings) -> None:
    stronger = settings.model_copy(update={"argon2_time_cost": settings.argon2_time_cost + 1})
    hashed = await hash_password("Correct-Horse-Battery-42", settings)
    check = await verify_password("Correct-Horse-Battery-42", hashed, stronger)
    assert check.valid
    assert check.needs_rehash


@pytest.mark.parametrize(
    ("password", "fragment"),
    [
        ("short1!", "at least 10"),
        ("x" * 129, "at most 128"),
        ("password123", "too common"),
        ("aaaaaaaaaaaa", "distinct"),
        ("ravikumar-2026!", "email"),
    ],
)
def test_password_policy_rejects(password: str, fragment: str) -> None:
    errors = password_policy_errors(password, email="ravikumar@acme.example.com")
    assert any(fragment in e for e in errors), errors


def test_password_policy_accepts_passphrase() -> None:
    assert password_policy_errors("Correct-Horse-Battery-42", email="a@b.example.com") == []


def test_opaque_tokens_are_random_and_stored_hashed() -> None:
    tokens = {generate_token() for _ in range(100)}
    assert len(tokens) == 100
    token = next(iter(tokens))
    assert len(token) >= 43  # >= 256 bits, URL-safe
    assert hash_token(token) == hash_token(token)
    assert hash_token(token) != token
    assert len(hash_token(token)) == 64
    assert tokens_equal("abc", "abc")
    assert not tokens_equal("abc", "abd")


def _token(settings: Settings, **overrides: object) -> str:
    token, _ = create_access_token(
        settings,
        user_id=uuid.uuid4(),
        organization_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        is_platform_admin=False,
        **overrides,  # type: ignore[arg-type]
    )
    return token


def test_access_token_round_trip(settings: Settings) -> None:
    user, org, sid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    token, expires = create_access_token(
        settings, user_id=user, organization_id=org, session_id=sid, is_platform_admin=False
    )
    claims = decode_access_token(token, settings)
    assert (claims.user_id, claims.organization_id, claims.session_id) == (user, org, sid)
    assert not claims.is_platform_admin
    assert expires - datetime.now(UTC) <= timedelta(minutes=settings.access_token_ttl_minutes)


def test_expired_token(settings: Settings) -> None:
    old = datetime.now(UTC) - timedelta(hours=1)
    with pytest.raises(InvalidTokenError) as exc:
        decode_access_token(_token(settings, now=old), settings)
    assert exc.value.reason == "expired"


@pytest.mark.parametrize(
    "mutate",
    [
        {"aud": "someone-else"},
        {"iss": "evil"},
        {"typ": "refresh"},
        {"sub": "not-a-uuid"},
    ],
)
def test_tokens_with_wrong_claims_are_invalid(settings: Settings, mutate: dict[str, str]) -> None:
    payload = jwt.decode(_token(settings), options={"verify_signature": False})
    payload.update(mutate)
    forged = jwt.encode(payload, settings.secret_key.get_secret_value(), algorithm="HS256")
    with pytest.raises(InvalidTokenError) as exc:
        decode_access_token(forged, settings)
    assert exc.value.reason == "invalid"


def test_token_signed_with_other_key_or_algorithm_is_invalid(settings: Settings) -> None:
    payload = jwt.decode(_token(settings), options={"verify_signature": False})
    for forged in (
        jwt.encode(payload, "a-completely-different-secret-key-value!", algorithm="HS256"),
        jwt.encode(payload, settings.secret_key.get_secret_value(), algorithm="HS512"),
        jwt.encode(payload, None, algorithm="none"),
    ):
        with pytest.raises(InvalidTokenError):
            decode_access_token(forged, settings)


@pytest.mark.parametrize(
    ("roles", "platform", "scope"),
    [
        ({SystemRole.AGENT.value}, False, DataScope.OWN),
        ({SystemRole.SUPERVISOR.value}, False, DataScope.TEAM),
        ({SystemRole.SUPERVISOR.value, SystemRole.ORG_ADMIN.value}, False, DataScope.ORGANIZATION),
        (set(), False, DataScope.OWN),
        ({SystemRole.PLATFORM_ADMIN.value}, True, DataScope.PLATFORM),
    ],
)
def test_scope_is_widest_role(roles: set[str], platform: bool, scope: DataScope) -> None:
    assert scope_for_roles(frozenset(roles), is_platform_admin=platform) is scope


def test_visible_user_ids_by_scope() -> None:
    me, mate = uuid.uuid4(), uuid.uuid4()

    def principal(role: str, team: frozenset[uuid.UUID] = frozenset()) -> Principal:
        return Principal(
            user_id=me,
            organization_id=uuid.uuid4(),
            session_id=uuid.uuid4(),
            email="x@acme.example.com",
            full_name="X",
            is_platform_admin=False,
            roles=frozenset({role}),
            permissions=frozenset(),
            team_member_ids=team,
        )

    assert principal(SystemRole.ORG_ADMIN.value).visible_user_ids() is None
    assert principal(SystemRole.SUPERVISOR.value, frozenset({mate})).visible_user_ids() == {
        me,
        mate,
    }
    assert principal(SystemRole.AGENT.value, frozenset({mate})).visible_user_ids() == {me}
