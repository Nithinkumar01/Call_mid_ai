"""Bucket export/import used by scripts/backup.sh and scripts/restore.sh (real S3 service)."""

from __future__ import annotations

import contextlib
import json
import uuid
from pathlib import Path

import pytest

from app import backup
from app.core.config import Settings
from app.integrations.storage.s3 import S3ObjectStorage


@pytest.mark.parametrize(
    "key", ["../etc/passwd", "/abs/key", "a//b", "a/./b", "a/../../b", "a\\b", ""]
)
def test_unsafe_keys_cannot_escape_the_backup_folder(tmp_path: Path, key: str) -> None:
    with pytest.raises(ValueError, match="unsafe object key"):
        backup._local_path(tmp_path, key)


async def test_export_import_round_trip_and_damage_detection(
    settings: Settings, tmp_path: Path
) -> None:
    # The source is the shared test bucket, read through a unique prefix; only the restore
    # target is a new bucket (SeaweedFS reserves volumes for every bucket).
    cfg = settings
    source = cfg.s3_bucket_recordings
    target = f"callmind-test-rs-{uuid.uuid4().hex[:8]}"
    prefix = f"backup-{uuid.uuid4().hex[:8]}/"
    a, b = f"{prefix}org-1/calls/a.wav", f"{prefix}org-2/calls/b.mp3"
    storage = S3ObjectStorage.from_settings(cfg)
    await storage.ensure_bucket()
    try:
        await storage.put_bytes(a, b"RIFF" + b"\x01" * 2000, "audio/wav")
        await storage.put_bytes(b, b"ID3" + b"\x02" * 500, "audio/mpeg")

        first = backup.export_bucket(cfg, tmp_path, prefix=prefix)
        assert first == {"objects": 2, "downloaded": 2, "bytes": 2004 + 503}
        # A second run into the same folder downloads nothing new.
        assert backup.export_bucket(cfg, tmp_path, prefix=prefix)["downloaded"] == 0
        old_manifest = tmp_path / "old-manifest.json"
        old_manifest.write_bytes((tmp_path / backup.MANIFEST).read_bytes())

        # Objects deleted later can still be restored from the older manifest.
        await storage.delete(b)
        assert backup.export_bucket(cfg, tmp_path, prefix=prefix)["objects"] == 1

        restored = backup.import_bucket(cfg, tmp_path, target, manifest=old_manifest)
        assert restored == {"objects": 2, "bytes": 2507}
        assert backup.count_bucket(cfg, target) == {"objects": 2, "bytes": 2507}
        copy = cfg.model_copy(update={"s3_bucket_recordings": target})
        info = await S3ObjectStorage.from_settings(copy).head(a)
        assert info is not None
        assert info.content_type == "audio/wav"

        # A damaged file stops the import before anything is uploaded.
        backup._local_path(tmp_path, a).write_bytes(b"corrupt")
        with pytest.raises(ValueError, match="missing or damaged"):
            backup.import_bucket(cfg, tmp_path, target)
        assert json.loads(old_manifest.read_text())["bucket"] == source
        assert backup.delete_bucket(cfg, target) == 2
        with pytest.raises(ValueError, match="refusing"):
            backup.delete_bucket(cfg, source)
    finally:
        for key in (a, b):
            await storage.delete(key)
        with contextlib.suppress(Exception):
            backup.delete_bucket(cfg, target)
