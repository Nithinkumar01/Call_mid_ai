"""Team visibility by scope, settings merge and locale validation."""

from __future__ import annotations

import uuid

import pytest

from app.core.locale import check_languages, check_timezone
from app.core.permissions import SystemRole
from app.core.principal import Principal
from app.schemas.organization import OrganizationSettings
from app.services.organization import _merge


def _principal(role: str, teams: frozenset[uuid.UUID] = frozenset()) -> Principal:
    return Principal(
        user_id=uuid.uuid4(),
        organization_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        email="x@acme.example.com",
        full_name="X",
        is_platform_admin=False,
        roles=frozenset({role}),
        permissions=frozenset(),
        supervised_team_ids=teams,
    )


def test_visible_team_ids_by_scope() -> None:
    team = uuid.uuid4()
    assert _principal(SystemRole.ORG_ADMIN.value).visible_team_ids() is None
    assert _principal(SystemRole.SUPERVISOR.value, frozenset({team})).visible_team_ids() == {team}
    assert _principal(SystemRole.SUPERVISOR.value).visible_team_ids() == frozenset()
    # An agent never sees teams, even if (wrongly) given team ids.
    assert _principal(SystemRole.AGENT.value, frozenset({team})).visible_team_ids() == frozenset()


def test_merge_is_deep_and_does_not_mutate() -> None:
    base = {"a": 1, "n": {"x": True, "y": False}}
    merged = _merge(base, {"n": {"y": True}, "b": [1]})
    assert merged == {"a": 1, "n": {"x": True, "y": True}, "b": [1]}
    assert base == {"a": 1, "n": {"x": True, "y": False}}


def test_settings_defaults_from_empty_json() -> None:
    settings = OrganizationSettings.model_validate({})
    assert settings.allowed_languages == ["en", "hi", "te"]
    assert settings.agents_can_upload is False


def test_locale_validation() -> None:
    assert check_timezone("Asia/Kolkata") == "Asia/Kolkata"
    with pytest.raises(ValueError, match="IANA"):
        check_timezone("IST")
    assert check_languages(["te", "en", "te"]) == ["te", "en"]
    with pytest.raises(ValueError, match="unsupported"):
        check_languages(["en", "klingon"])
