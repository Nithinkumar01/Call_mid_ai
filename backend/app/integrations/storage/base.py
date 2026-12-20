"""Object storage interface.

Recordings are never stored in PostgreSQL. All audio lives in a private bucket and is accessed
only through short-lived signed URLs, issued after an authorization check. Browsers upload
straight to the bucket with signed URLs, so the API never buffers audio (REC-02).

Keys are built only by the server (see ``app.services.calls``); a client can never choose one.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True, slots=True)
class ObjectInfo:
    size: int
    content_type: str | None


@dataclass(frozen=True, slots=True)
class UploadedPart:
    part_number: int
    etag: str
    size: int


class ObjectStorage(Protocol):
    bucket: str

    async def check(self) -> None:
        """Raise if the bucket is unreachable or not accessible with our credentials."""

    async def ensure_bucket(self) -> bool:
        """Create the private bucket if missing. Returns True if it was created."""

    async def configure_cors(self, origins: list[str]) -> None:
        """Allow these browser origins to PUT (upload) and GET (play) with signed URLs."""

    # --- Uploads ----------------------------------------------------------------------------
    async def presign_put(self, key: str, content_type: str, ttl_seconds: int) -> str: ...

    async def create_multipart(self, key: str, content_type: str) -> str:
        """Start a multipart upload and return its upload id."""

    async def presign_part(
        self, key: str, upload_id: str, part_number: int, ttl_seconds: int
    ) -> str: ...

    async def list_parts(self, key: str, upload_id: str) -> list[UploadedPart]: ...

    async def complete_multipart(
        self, key: str, upload_id: str, parts: list[UploadedPart]
    ) -> None: ...

    async def abort_multipart(self, key: str, upload_id: str) -> None:
        """Abort an unfinished multipart upload. Missing uploads are ignored."""

    async def put_bytes(self, key: str, data: bytes, content_type: str) -> None: ...

    # --- Reads ------------------------------------------------------------------------------
    async def head(self, key: str) -> ObjectInfo | None:
        """Object size and type, or ``None`` if it does not exist."""

    async def read_range(self, key: str, start: int, length: int) -> bytes: ...

    async def download(self, key: str, path: Path) -> int:
        """Stream the object to a local file; returns the number of bytes written."""

    async def sha256(self, key: str) -> tuple[str, int]:
        """Stream the object and return (hex digest, bytes read). Memory use is constant."""

    async def presign_get(
        self,
        key: str,
        ttl_seconds: int,
        *,
        filename: str | None = None,
        content_type: str | None = None,
        internal: bool = False,
    ) -> str:
        """A signed GET URL. ``internal`` signs for the server-side endpoint (worker tools)."""

    async def copy(self, source_key: str, dest_key: str) -> None:
        """Server-side copy within the bucket (no data passes through the caller)."""

    # --- Deletion ---------------------------------------------------------------------------
    async def delete(self, key: str) -> None:
        """Delete an object. Deleting a missing object is not an error."""
