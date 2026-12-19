"""Organization logo (ORG-01).

The logo is small, so unlike audio it passes through the API: that lets the server check the
image signature *before* anything is stored. PNG, JPEG and WebP are accepted; SVG is not (it can
carry script). The file lives in private storage and is shown through short-lived signed URLs.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import NotFoundError, PermissionDeniedError, UnprocessableError
from app.core.media import IMAGE_TYPES, sniff_image_type
from app.core.permissions import P
from app.core.principal import Principal
from app.integrations.storage.base import ObjectStorage
from app.repositories.organization import CurrentOrganizationRepository
from app.schemas.organization import LogoUrlResponse
from app.services.audit import AuditService, RequestMeta
from app.utils.ids import uuid7

logger = logging.getLogger(__name__)

LOGO_URL_TTL_SECONDS = 3600
_ALIASES = {"image/jpg": "image/jpeg", "image/pjpeg": "image/jpeg"}


class OrganizationLogoService:
    def __init__(
        self,
        session: AsyncSession,
        meta: RequestMeta,
        principal: Principal,
        storage: ObjectStorage,
        settings: Settings,
    ) -> None:
        if principal.organization_id is None:
            raise PermissionDeniedError("This is only available inside an organization.")
        self.session = session
        self.principal = principal
        self.org_id: uuid.UUID = principal.organization_id
        self.storage = storage
        self.settings = settings
        self.audit = AuditService(session, meta)

    async def url(self) -> LogoUrlResponse:
        if not self.principal.has(P.ORG_READ):
            raise PermissionDeniedError()
        org = await CurrentOrganizationRepository(self.session).get()
        if org is None or org.logo_storage_key is None:
            return LogoUrlResponse(url=None, expires_at=None, updated_at=None)
        content_type = next(
            (t for t, ext in IMAGE_TYPES.items() if org.logo_storage_key.endswith(f".{ext}")),
            None,
        )
        url = await self.storage.presign_get(
            org.logo_storage_key, LOGO_URL_TTL_SECONDS, content_type=content_type
        )
        return LogoUrlResponse(
            url=url,
            expires_at=datetime.now(UTC) + timedelta(seconds=LOGO_URL_TTL_SECONDS),
            updated_at=org.logo_updated_at,
        )

    async def upload(self, declared_type: str, data: bytes) -> LogoUrlResponse:
        if not self.principal.has(P.ORG_UPDATE):
            raise PermissionDeniedError()
        declared = _ALIASES.get(declared_type, declared_type)
        detected = sniff_image_type(data[:16])
        if detected is None or declared not in IMAGE_TYPES:
            raise UnprocessableError("Upload a PNG, JPEG or WebP image.", code="unsupported_image")
        if detected != declared:
            raise UnprocessableError(
                "The image's content doesn't match its type.", code="image_type_mismatch"
            )
        key = f"org/{self.org_id}/branding/logo-{uuid7()}.{IMAGE_TYPES[detected]}"
        await self.storage.put_bytes(key, data, detected)
        repo = CurrentOrganizationRepository(self.session)
        org = await repo.get()
        if org is None:
            await self.storage.delete(key)
            raise NotFoundError("Organization not found.")
        await self.session.refresh(org, with_for_update=True)
        previous = org.logo_storage_key
        org.logo_storage_key = key
        org.logo_updated_at = datetime.now(UTC)
        self.audit.record(
            "organization.logo_updated",
            organization_id=self.org_id,
            actor_user_id=self.principal.user_id,
            resource_type="organization",
            resource_id=self.org_id,
            details={"bytes": len(data), "content_type": detected},
        )
        await self.session.commit()
        await self._delete_quietly(previous)
        return await self.url()

    async def remove(self) -> None:
        if not self.principal.has(P.ORG_UPDATE):
            raise PermissionDeniedError()
        org = await CurrentOrganizationRepository(self.session).get()
        if org is None:
            raise NotFoundError("Organization not found.")
        await self.session.refresh(org, with_for_update=True)
        previous = org.logo_storage_key
        if previous is None:
            return
        org.logo_storage_key = None
        org.logo_updated_at = datetime.now(UTC)
        self.audit.record(
            "organization.logo_removed",
            organization_id=self.org_id,
            actor_user_id=self.principal.user_id,
            resource_type="organization",
            resource_id=self.org_id,
        )
        await self.session.commit()
        await self._delete_quietly(previous)

    async def _delete_quietly(self, key: str | None) -> None:
        if key is None:
            return
        try:
            await self.storage.delete(key)
        except Exception:  # an orphaned old logo is harmless; the new one is already live
            logger.exception("old_logo_delete_failed")
