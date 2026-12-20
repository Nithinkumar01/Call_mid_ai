"""S3-compatible object storage (AWS S3 in production; SeaweedFS locally)."""

from __future__ import annotations

import asyncio
import hashlib
import logging
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import quote

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from app.core.config import Settings
from app.integrations.storage.base import ObjectInfo, UploadedPart

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

logger = logging.getLogger(__name__)


_CHUNK = 1024 * 1024
_MISSING = ("404", "NoSuchKey", "NotFound", "NoSuchUpload")


def _code(exc: ClientError) -> str:
    return str(exc.response.get("Error", {}).get("Code", ""))


def content_disposition(filename: str | None) -> str:
    """``inline`` with an RFC 6266 UTF-8 filename; never lets a name break the header."""
    if not filename:
        return "inline"
    safe = "".join(ch for ch in filename if ch.isprintable() and ch not in '"\\/\r\n')[:150]
    ascii_name = safe.encode("ascii", "ignore").decode() or "recording"
    return f"inline; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(safe)}"


class S3ObjectStorage:
    def __init__(
        self, client: S3Client, bucket: str, presign_client: S3Client | None = None
    ) -> None:
        self._client = client
        # Signs URLs for browsers. Signing is local (no network); the host is part of the
        # signature, so browser URLs must be signed for the endpoint browsers actually reach.
        self._presign = presign_client or client
        self.bucket = bucket

    @classmethod
    def from_settings(cls, settings: Settings) -> S3ObjectStorage:
        client = cls._make_client(settings, settings.s3_endpoint_url)
        presign = None
        if settings.s3_public_endpoint_url and (
            settings.s3_public_endpoint_url != settings.s3_endpoint_url
        ):
            presign = cls._make_client(settings, settings.s3_public_endpoint_url)
        return cls(client, settings.s3_bucket_recordings, presign)

    @staticmethod
    def _make_client(settings: Settings, endpoint_url: str | None) -> S3Client:
        return boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            region_name=settings.s3_region,
            aws_access_key_id=(
                settings.s3_access_key_id.get_secret_value() if settings.s3_access_key_id else None
            ),
            aws_secret_access_key=(
                settings.s3_secret_access_key.get_secret_value()
                if settings.s3_secret_access_key
                else None
            ),
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path" if settings.s3_force_path_style else "auto"},
                connect_timeout=3,
                read_timeout=10,
                retries={"max_attempts": 3, "mode": "standard"},
            ),
        )

    async def check(self) -> None:
        await asyncio.to_thread(self._client.head_bucket, Bucket=self.bucket)

    async def ensure_bucket(self) -> bool:
        return await asyncio.to_thread(self._ensure_bucket_sync)

    def _ensure_bucket_sync(self) -> bool:
        try:
            self._client.head_bucket(Bucket=self.bucket)
            created = False
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") not in ("404", "NoSuchBucket", "NotFound"):
                raise
            region = self._client.meta.region_name
            if region and region != "us-east-1":
                self._client.create_bucket(
                    Bucket=self.bucket,
                    CreateBucketConfiguration={"LocationConstraint": region},  # type: ignore[typeddict-item]
                )
            else:
                self._client.create_bucket(Bucket=self.bucket)
            created = True
        # Recordings must never be public. Not every S3-compatible server implements these APIs,
        # so failures are logged (production uses AWS S3, where they are enforced).
        try:
            self._client.put_public_access_block(
                Bucket=self.bucket,
                PublicAccessBlockConfiguration={
                    "BlockPublicAcls": True,
                    "IgnorePublicAcls": True,
                    "BlockPublicPolicy": True,
                    "RestrictPublicBuckets": True,
                },
            )
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            logger.warning(
                "public_access_block_unsupported", extra={"bucket": self.bucket, "error_code": code}
            )
        return created

    async def configure_cors(self, origins: list[str]) -> None:
        if not origins:
            return
        rules = {
            "CORSRules": [
                {
                    "AllowedOrigins": origins,
                    "AllowedMethods": ["PUT", "GET", "HEAD"],
                    "AllowedHeaders": ["content-type", "range"],
                    "ExposeHeaders": ["ETag", "Content-Length", "Content-Range"],
                    "MaxAgeSeconds": 600,
                }
            ]
        }
        await asyncio.to_thread(
            self._client.put_bucket_cors,
            Bucket=self.bucket,
            CORSConfiguration=rules,  # type: ignore[arg-type]
        )

    # --- Uploads --------------------------------------------------------------------------
    async def presign_put(self, key: str, content_type: str, ttl_seconds: int) -> str:
        return self._presign.generate_presigned_url(
            "put_object",
            Params={"Bucket": self.bucket, "Key": key, "ContentType": content_type},
            ExpiresIn=ttl_seconds,
        )

    async def create_multipart(self, key: str, content_type: str) -> str:
        result = await asyncio.to_thread(
            self._client.create_multipart_upload,
            Bucket=self.bucket,
            Key=key,
            ContentType=content_type,
        )
        return result["UploadId"]

    async def presign_part(
        self, key: str, upload_id: str, part_number: int, ttl_seconds: int
    ) -> str:
        return self._presign.generate_presigned_url(
            "upload_part",
            Params={
                "Bucket": self.bucket,
                "Key": key,
                "UploadId": upload_id,
                "PartNumber": part_number,
            },
            ExpiresIn=ttl_seconds,
        )

    async def list_parts(self, key: str, upload_id: str) -> list[UploadedPart]:
        return await asyncio.to_thread(self._list_parts_sync, key, upload_id)

    def _list_parts_sync(self, key: str, upload_id: str) -> list[UploadedPart]:
        parts: list[UploadedPart] = []
        marker = 0
        while True:
            page = self._client.list_parts(
                Bucket=self.bucket, Key=key, UploadId=upload_id, PartNumberMarker=marker
            )
            parts.extend(
                UploadedPart(p["PartNumber"], p["ETag"], p["Size"]) for p in page.get("Parts", [])
            )
            if not page.get("IsTruncated"):
                return parts
            marker = int(page["NextPartNumberMarker"])

    async def complete_multipart(self, key: str, upload_id: str, parts: list[UploadedPart]) -> None:
        await asyncio.to_thread(
            self._client.complete_multipart_upload,
            Bucket=self.bucket,
            Key=key,
            UploadId=upload_id,
            MultipartUpload={
                "Parts": [{"PartNumber": p.part_number, "ETag": p.etag} for p in parts]
            },
        )

    async def abort_multipart(self, key: str, upload_id: str) -> None:
        try:
            await asyncio.to_thread(
                self._client.abort_multipart_upload,
                Bucket=self.bucket,
                Key=key,
                UploadId=upload_id,
            )
        except ClientError as exc:
            if _code(exc) not in _MISSING:
                raise

    async def put_bytes(self, key: str, data: bytes, content_type: str) -> None:
        await asyncio.to_thread(
            self._client.put_object,
            Bucket=self.bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
        )

    # --- Reads ----------------------------------------------------------------------------
    async def head(self, key: str) -> ObjectInfo | None:
        try:
            result = await asyncio.to_thread(self._client.head_object, Bucket=self.bucket, Key=key)
        except ClientError as exc:
            if _code(exc) in _MISSING:
                return None
            raise
        return ObjectInfo(size=int(result["ContentLength"]), content_type=result.get("ContentType"))

    async def read_range(self, key: str, start: int, length: int) -> bytes:
        def _read() -> bytes:
            body = self._client.get_object(
                Bucket=self.bucket, Key=key, Range=f"bytes={start}-{start + length - 1}"
            )["Body"]
            with body:
                return body.read(length)

        return await asyncio.to_thread(_read)

    async def download(self, key: str, path: Path) -> int:
        def _download() -> int:
            size = 0
            body = self._client.get_object(Bucket=self.bucket, Key=key)["Body"]
            with body, path.open("wb") as out:
                for chunk in body.iter_chunks(_CHUNK):
                    out.write(chunk)
                    size += len(chunk)
            return size

        return await asyncio.to_thread(_download)

    async def sha256(self, key: str) -> tuple[str, int]:
        def _digest() -> tuple[str, int]:
            digest = hashlib.sha256()
            size = 0
            body = self._client.get_object(Bucket=self.bucket, Key=key)["Body"]
            with body:
                for chunk in body.iter_chunks(_CHUNK):
                    digest.update(chunk)
                    size += len(chunk)
            return digest.hexdigest(), size

        return await asyncio.to_thread(_digest)

    async def presign_get(
        self,
        key: str,
        ttl_seconds: int,
        *,
        filename: str | None = None,
        content_type: str | None = None,
        internal: bool = False,
    ) -> str:
        params: dict[str, str] = {
            "Bucket": self.bucket,
            "Key": key,
            "ResponseContentDisposition": content_disposition(filename),
        }
        if content_type:
            params["ResponseContentType"] = content_type
        client = self._client if internal else self._presign
        return client.generate_presigned_url("get_object", Params=params, ExpiresIn=ttl_seconds)

    async def copy(self, source_key: str, dest_key: str) -> None:
        await asyncio.to_thread(
            self._client.copy_object,
            Bucket=self.bucket,
            Key=dest_key,
            CopySource={"Bucket": self.bucket, "Key": source_key},
            MetadataDirective="COPY",
        )

    # --- Deletion -------------------------------------------------------------------------
    async def delete(self, key: str) -> None:
        try:
            await asyncio.to_thread(self._client.delete_object, Bucket=self.bucket, Key=key)
        except ClientError as exc:
            if _code(exc) not in _MISSING:
                raise
