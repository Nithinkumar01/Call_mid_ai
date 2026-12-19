"""Operational commands.

Usage:  python -m app.cli ensure-storage
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.integrations.storage.s3 import S3ObjectStorage

logger = logging.getLogger("callmind.cli")


async def _ensure_storage() -> int:
    settings = get_settings()
    storage = S3ObjectStorage.from_settings(settings)
    created = await storage.ensure_bucket()
    await storage.check()
    logger.info("storage_ready", extra={"bucket": storage.bucket, "bucket_created": created})
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("ensure-storage", help="Create the private recordings bucket if missing")
    args = parser.parse_args(argv)

    settings = get_settings()
    configure_logging(settings.log_level, json_logs=settings.log_json)
    if args.command == "ensure-storage":
        return asyncio.run(_ensure_storage())
    return 2


if __name__ == "__main__":
    sys.exit(main())
