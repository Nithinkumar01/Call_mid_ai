"""Object storage interface.

Recordings are never stored in PostgreSQL. All audio lives in a private bucket and is
accessed only through short-lived signed URLs issued after an authorization check.
Upload/download operations are added in Phase 5; Phase 1 needs health checks and bucket setup.
"""

from __future__ import annotations

from typing import Protocol


class ObjectStorage(Protocol):
    bucket: str

    async def check(self) -> None:
        """Raise if the bucket is unreachable or not accessible with our credentials."""

    async def ensure_bucket(self) -> bool:
        """Create the private bucket if missing. Returns True if it was created."""
