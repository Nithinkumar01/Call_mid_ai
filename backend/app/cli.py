"""Operational commands.

Usage:
    python -m app.cli ensure-storage
    python -m app.cli create-platform-admin --email admin@example.com --name "Ops Admin"
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import logging
import os
import sys
from pathlib import Path

from app.core.config import get_settings
from app.core.database import create_engine, create_session_factory
from app.core.logging import configure_logging
from app.core.permissions import SystemRole
from app.core.security import hash_password, password_policy_errors
from app.core.tenancy import TenantContext, tenant_session
from app.integrations.storage.s3 import S3ObjectStorage

logger = logging.getLogger("callmind.cli")


async def _ensure_storage() -> int:
    settings = get_settings()
    storage = S3ObjectStorage.from_settings(settings)
    created = await storage.ensure_bucket()
    await storage.check()
    # Browsers upload and play recordings directly with signed URLs; only the app's own
    # origins may do so.
    origins = settings.storage_cors_origins
    await storage.configure_cors(origins)
    logger.info(
        "storage_ready",
        extra={"bucket": storage.bucket, "bucket_created": created, "cors_origins": origins},
    )
    return 0


async def _create_platform_admin(email: str, full_name: str, password: str) -> int:
    """Create a Platform Super Admin using the runtime role under platform context (RLS-aware)."""
    from app.models import User
    from app.models.enums import UserStatus
    from app.repositories.auth import PreAuthLookups, RoleRepository

    settings = get_settings()
    errors = password_policy_errors(password, email=email)
    if errors:
        print("Password " + "; ".join(errors), file=sys.stderr)
        return 1
    engine = create_engine(settings)
    try:
        factory = create_session_factory(engine)
        async with tenant_session(factory, TenantContext.for_platform_admin()) as session:
            if await PreAuthLookups(session).user_by_email(email) is not None:
                print(f"A user with email {email} already exists.", file=sys.stderr)
                return 1
            user = User(
                organization_id=None,
                is_platform_admin=True,
                email=email,
                full_name=full_name,
                password_hash=await hash_password(password, settings),
                status=UserStatus.ACTIVE.value,
            )
            session.add(user)
            await session.flush()
            await RoleRepository(session).set_user_roles(
                user, {SystemRole.PLATFORM_ADMIN.value}, None
            )
            await session.commit()
            logger.info("platform_admin_created", extra={"user_id": str(user.id)})
    finally:
        await engine.dispose()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("ensure-storage", help="Create the private recordings bucket if missing")
    admin = sub.add_parser(
        "create-platform-admin",
        help="Create a Platform Super Admin (password from CALLMIND_ADMIN_PASSWORD or prompt)",
    )
    admin.add_argument("--email", required=True)
    admin.add_argument("--name", required=True)
    export = sub.add_parser("storage-export", help="Copy the recordings bucket into a folder")
    export.add_argument("dest", type=Path)
    export.add_argument("--bucket", help="Bucket to read (default: the recordings bucket)")
    export.add_argument("--prefix", default="", help="Only keys starting with this")
    restore = sub.add_parser("storage-import", help="Upload a storage-export folder into a bucket")
    restore.add_argument("src", type=Path)
    restore.add_argument("--bucket", help="Target bucket (default: the recordings bucket)")
    restore.add_argument("--manifest", type=Path, help="Manifest to use (default: the folder's)")
    count = sub.add_parser("storage-count", help="Count the objects and bytes in a bucket")
    count.add_argument("--bucket", required=True)
    drop = sub.add_parser("storage-drop-bucket", help="Empty and remove a scratch bucket")
    drop.add_argument("--bucket", required=True)
    args = parser.parse_args(argv)

    settings = get_settings()
    configure_logging(settings.log_level, json_logs=settings.log_json)
    if args.command == "ensure-storage":
        return asyncio.run(_ensure_storage())
    if args.command == "create-platform-admin":
        password = os.environ.get("CALLMIND_ADMIN_PASSWORD") or getpass.getpass("Password: ")
        return asyncio.run(
            _create_platform_admin(args.email.strip().lower(), args.name.strip(), password)
        )
    if args.command.startswith("storage-"):
        from app import backup

        result: object
        if args.command == "storage-export":
            result = backup.export_bucket(settings, args.dest, args.bucket, args.prefix)
        elif args.command == "storage-import":
            result = backup.import_bucket(settings, args.src, args.bucket, args.manifest)
        elif args.command == "storage-count":
            result = backup.count_bucket(settings, args.bucket)
        else:
            result = {"removed": backup.delete_bucket(settings, args.bucket)}
        print(json.dumps(result))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
