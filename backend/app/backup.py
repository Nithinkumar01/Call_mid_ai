"""Copy the recordings bucket to a local folder and back (backups and restore drills).

``export_bucket`` writes every object under ``<dest>/objects/<key>`` plus ``manifest.json``
(key, size, content type, SHA-256). Objects already in ``dest`` with the same size and digest
are not downloaded again, so running it into the same folder is incremental.

``import_bucket`` uploads such a folder into a bucket (the configured one, or another for a
drill) after checking each file against the manifest; nothing is uploaded if a file is
missing or damaged.

The database is backed up separately with ``pg_dump`` (see ``scripts/backup.sh``).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.core.config import Settings
from app.integrations.storage.s3 import S3ObjectStorage

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

MANIFEST = "manifest.json"
_CHUNK = 1024 * 1024


@dataclass(frozen=True, slots=True)
class Entry:
    key: str
    size: int
    content_type: str | None
    sha256: str


def _client(settings: Settings) -> S3Client:
    return S3ObjectStorage._make_client(settings, settings.s3_endpoint_url)


def _local_path(root: Path, key: str) -> Path:
    """Where ``key`` is stored under ``root``; refuses keys that would escape it."""
    parts = key.split("/")
    if any(p in ("", ".", "..") or "\\" in p for p in parts):
        raise ValueError(f"unsafe object key: {key!r}")
    return root.joinpath("objects", *parts)


def _digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(_CHUNK):
            h.update(chunk)
    return h.hexdigest()


def _load_manifest(root: Path, manifest: Path | None = None) -> dict[str, Entry]:
    path = manifest or root / MANIFEST
    if not path.exists():
        return {}
    data: dict[str, Any] = json.loads(path.read_text("utf-8"))
    return {e["key"]: Entry(**e) for e in data["objects"]}


def export_bucket(
    settings: Settings, dest: Path, bucket: str | None = None, prefix: str = ""
) -> dict[str, int]:
    client = _client(settings)
    bucket = bucket or settings.s3_bucket_recordings
    previous = _load_manifest(dest)
    entries: list[Entry] = []
    downloaded = 0
    pages = client.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix)
    for page in pages:
        for obj in page.get("Contents", []):
            key, size = obj["Key"], obj["Size"]
            path = _local_path(dest, key)
            known = previous.get(key)
            if known and known.size == size and path.exists() and _digest(path) == known.sha256:
                entries.append(known)
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            result = client.get_object(Bucket=bucket, Key=key)
            h = hashlib.sha256()
            tmp = path.with_name(path.name + ".part")
            body = result["Body"]
            with body, tmp.open("wb") as out:
                for chunk in body.iter_chunks(_CHUNK):
                    out.write(chunk)
                    h.update(chunk)
            tmp.replace(path)
            entries.append(Entry(key, size, result.get("ContentType"), h.hexdigest()))
            downloaded += 1
    manifest = {"bucket": bucket, "objects": [asdict(e) for e in entries]}
    tmp_manifest = dest / (MANIFEST + ".part")
    dest.mkdir(parents=True, exist_ok=True)
    tmp_manifest.write_text(json.dumps(manifest, indent=1), "utf-8")
    tmp_manifest.replace(dest / MANIFEST)
    return {
        "objects": len(entries),
        "downloaded": downloaded,
        "bytes": sum(e.size for e in entries),
    }


def verify_export(root: Path, manifest: Path | None = None) -> list[Entry]:
    """The manifest's entries, after checking every file; raises if one is missing or changed.

    ``manifest`` defaults to the folder's own; an older copy restores the bucket as it was then
    (exports never delete files, so the folder still holds every object an older one lists).
    """
    path = manifest or root / MANIFEST
    if not path.exists():
        raise FileNotFoundError(f"{path} not found")
    entries = list(_load_manifest(root, path).values())
    for e in entries:
        path = _local_path(root, e.key)
        if not path.exists() or path.stat().st_size != e.size or _digest(path) != e.sha256:
            raise ValueError(f"backup file missing or damaged: {e.key}")
    return entries


def import_bucket(
    settings: Settings, src: Path, bucket: str | None = None, manifest: Path | None = None
) -> dict[str, int]:
    entries = verify_export(src, manifest)
    client = _client(settings)
    target = bucket or settings.s3_bucket_recordings
    if bucket and bucket != settings.s3_bucket_recordings:
        try:
            client.head_bucket(Bucket=target)
        except client.exceptions.ClientError:
            client.create_bucket(Bucket=target)
    for e in entries:
        extra = {"ContentType": e.content_type} if e.content_type else {}
        with _local_path(src, e.key).open("rb") as f:
            client.put_object(Bucket=target, Key=e.key, Body=f, **extra)  # type: ignore[arg-type]
    return {"objects": len(entries), "bytes": sum(e.size for e in entries)}


def count_bucket(settings: Settings, bucket: str, prefix: str = "") -> dict[str, int]:
    client = _client(settings)
    objects = size = 0
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            objects += 1
            size += obj["Size"]
    return {"objects": objects, "bytes": size}


def delete_bucket(settings: Settings, bucket: str) -> int:
    """Empty and remove ``bucket`` (drill clean-up). Refuses the configured recordings bucket."""
    if bucket == settings.s3_bucket_recordings:
        raise ValueError("refusing to delete the configured recordings bucket")
    client = _client(settings)
    removed = 0
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket):
        keys = [{"Key": o["Key"]} for o in page.get("Contents", [])]
        if keys:
            client.delete_objects(Bucket=bucket, Delete={"Objects": keys})  # type: ignore[typeddict-item]
            removed += len(keys)
    client.delete_bucket(Bucket=bucket)
    return removed
