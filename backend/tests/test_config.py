from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from app.core.config import Settings

BASE: dict[str, Any] = {
    "secret_key": "x" * 40,
    "db_app_password": "app-pw",
    "task_dispatch": "celery",  # the test environment itself runs jobs inline
    "_env_file": None,
}


def make(**overrides: Any) -> Settings:
    return Settings(**{**BASE, **overrides})


def test_cors_origins_parsed_from_comma_separated_string() -> None:
    s = make(cors_origins="http://a.test, http://b.test/ ,")
    assert s.cors_origins == ["http://a.test", "http://b.test"]


def test_secret_key_minimum_length() -> None:
    with pytest.raises(ValidationError):
        make(secret_key="short")


def test_production_rejects_placeholder_secret() -> None:
    with pytest.raises(ValidationError, match="placeholder"):
        make(environment="production", secret_key="change-me-" + "a" * 40)


def test_production_rejects_wildcard_and_insecure_cors() -> None:
    with pytest.raises(ValidationError, match="'\\*'"):
        make(environment="production", cors_origins="*")
    with pytest.raises(ValidationError, match="https"):
        make(environment="production", cors_origins="http://app.callmind.test")


PROD: dict[str, Any] = {
    "environment": "production",
    "cors_origins": "https://app.callmind.test",
    "app_base_url": "https://app.callmind.test",
}


def test_production_requires_https_app_url_and_secure_cookies() -> None:
    with pytest.raises(ValidationError, match="APP_BASE_URL"):
        make(**{**PROD, "app_base_url": "http://app.callmind.test"})
    with pytest.raises(ValidationError, match="COOKIE_SECURE"):
        make(**PROD, cookie_secure=False)
    assert make(**PROD).secure_cookies is True
    assert make().secure_cookies is False  # development over plain http


def test_production_requires_celery_dispatch() -> None:
    with pytest.raises(ValidationError, match="TASK_DISPATCH"):
        make(**PROD, task_dispatch="inline")
    assert make(task_dispatch="inline").task_dispatch == "inline"  # development only


def test_playback_urls_live_at_most_five_minutes() -> None:
    with pytest.raises(ValidationError):
        make(playback_url_ttl_seconds=301)  # REC-06


def test_storage_cors_origins_include_app_and_exclude_wildcard() -> None:
    s = make(app_base_url="https://app.callmind.test/", cors_origins="*,https://x.test")
    assert s.storage_cors_origins == ["https://app.callmind.test", "https://x.test"]


def test_docs_disabled_by_default_in_production() -> None:
    s = make(**PROD)
    assert s.show_docs is False
    assert make().show_docs is True


def test_database_urls_use_separate_roles() -> None:
    s = make(db_owner_password="owner-pw")
    assert s.database_url.username == "callmind_app"
    assert s.migration_database_url.username == "callmind_owner"


def test_migration_url_requires_owner_password() -> None:
    with pytest.raises(RuntimeError):
        _ = make().migration_database_url


def test_empty_s3_endpoint_means_aws() -> None:
    assert make(s3_endpoint_url="").s3_endpoint_url is None


async def test_production_app_hides_docs() -> None:
    from httpx import ASGITransport, AsyncClient

    from app.main import create_app

    app = create_app(make(**PROD))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.get("/api/docs")).status_code == 404
        assert (await c.get("/api/openapi.json")).status_code == 404
        assert "Strict-Transport-Security" in (await c.get("/health/live")).headers
