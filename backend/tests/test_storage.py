"""S3 storage adapter against the real S3-compatible service (SeaweedFS locally)."""

from __future__ import annotations

import uuid

import pytest
from botocore.exceptions import ClientError

from app.cli import main as cli_main
from app.core.config import Settings
from app.integrations.storage.s3 import S3ObjectStorage


async def test_ensure_bucket_creates_once_then_is_idempotent(settings: Settings) -> None:
    bucket = f"callmind-test-{uuid.uuid4().hex[:10]}"
    storage = S3ObjectStorage.from_settings(
        settings.model_copy(update={"s3_bucket_recordings": bucket})
    )
    try:
        assert await storage.ensure_bucket() is True
        assert await storage.ensure_bucket() is False
        await storage.check()
    finally:
        storage._client.delete_bucket(Bucket=bucket)


async def test_check_fails_for_missing_bucket(settings: Settings) -> None:
    storage = S3ObjectStorage.from_settings(
        settings.model_copy(update={"s3_bucket_recordings": f"missing-{uuid.uuid4().hex[:10]}"})
    )
    with pytest.raises(ClientError):
        await storage.check()


async def test_check_fails_with_wrong_credentials(settings: Settings) -> None:
    from pydantic import SecretStr

    storage = S3ObjectStorage.from_settings(
        settings.model_copy(update={"s3_secret_access_key": SecretStr("wrong-secret")})
    )
    with pytest.raises(ClientError):
        await storage.check()


def test_cli_ensure_storage_succeeds_against_real_storage() -> None:
    assert cli_main(["ensure-storage"]) == 0


def test_cli_rejects_unknown_command() -> None:
    with pytest.raises(SystemExit):
        cli_main(["drop-everything"])
