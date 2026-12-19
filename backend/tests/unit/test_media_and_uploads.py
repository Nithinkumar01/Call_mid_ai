"""Pure logic of Module 5: format rules, sniffing, ffprobe parsing, URLs, validation."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.core.media import (
    AUDIO_FORMATS,
    audio_format_for,
    sniff_audio_family,
    sniff_image_type,
)
from app.core.principal import Principal
from app.integrations.media.ffprobe import parse_probe
from app.integrations.storage.s3 import content_disposition
from app.models.call import CONSENT_STATEMENT_VERSION
from app.schemas.call import UploadCreateRequest
from app.services.calls import final_key, scope_filter, staging_key
from app.services.processing import backoff_seconds
from tests.media import wav_bytes

SIGNATURES = {
    "wav": wav_bytes(0.1)[:64],
    "mp3_id3": b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\x00" * 20,
    "mp3_frame": b"\xff\xfb\x90\x64" + b"\x00" * 20,
    "ogg": b"OggS\x00\x02" + b"\x00" * 20,
    "flac": b"fLaC\x00\x00\x00\x22" + b"\x00" * 20,
    "webm": b"\x1a\x45\xdf\xa3\x9f" + b"\x00" * 20,
    "m4a": b"\x00\x00\x00\x20ftypM4A " + b"\x00" * 20,
}


@pytest.mark.parametrize(
    ("name", "family"),
    [
        ("wav", "wav"),
        ("mp3_id3", "mp3"),
        ("mp3_frame", "mp3"),
        ("ogg", "ogg"),
        ("flac", "flac"),
        ("webm", "webm"),
        ("m4a", "mp4"),
    ],
)
def test_audio_signatures(name: str, family: str) -> None:
    assert sniff_audio_family(SIGNATURES[name]) == family


@pytest.mark.parametrize(
    "head",
    [
        b"MZ\x90\x00",  # Windows executable
        b"%PDF-1.7",
        b"PK\x03\x04",  # zip / docx
        b"\x7fELF",
        b"<html><script>",
        b"\xff\xf1\x50\x80",  # raw AAC (ADTS) is not an accepted container
        b"RIFF\x00\x00\x00\x00AVI ",  # RIFF, but video
        b"",
    ],
)
def test_non_audio_is_not_recognized(head: bytes) -> None:
    assert sniff_audio_family(head) is None


def test_extensions_and_content_types() -> None:
    assert audio_format_for("Call.MP3") == ("mp3", AUDIO_FORMATS["mp3"])
    assert audio_format_for("archive.tar.ogg")[0] == "ogg"  # type: ignore[index]
    for name in ("noextension", "setup.exe", "call.wav.exe", "call.mp4", "x."):
        assert audio_format_for(name) is None, name
    assert AUDIO_FORMATS["wav"].canonical_content_type == "audio/wav"
    assert "audio/x-m4a" in AUDIO_FORMATS["m4a"].content_types


def test_image_signatures_exclude_svg() -> None:
    assert sniff_image_type(b"\x89PNG\r\n\x1a\n....") == "image/png"
    assert sniff_image_type(b"\xff\xd8\xff\xe0") == "image/jpeg"
    assert sniff_image_type(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == "image/webp"
    assert sniff_image_type(b"<svg xmlns=") is None
    assert sniff_image_type(b"GIF89a") is None


def test_parse_probe_ignores_cover_art_and_reads_audio() -> None:
    probe = parse_probe(
        {
            "format": {
                "format_name": "mov,mp4,m4a,3gp,3g2,mj2",
                "duration": "61.4567",
                "bit_rate": "32000",
            },
            "streams": [
                {"codec_type": "audio", "codec_name": "aac", "channels": 2, "sample_rate": "44100"},
                {"codec_type": "video", "codec_name": "mjpeg", "disposition": {"attached_pic": 1}},
            ],
        }
    )
    assert probe.audio_streams == 1
    assert probe.video_streams == 0
    assert probe.format_names >= {"mp4", "m4a"}
    assert probe.duration_seconds == Decimal("61.457")
    assert (probe.codec, probe.channels, probe.sample_rate, probe.bit_rate) == (
        "aac",
        2,
        44100,
        32000,
    )


def test_parse_probe_handles_missing_and_hostile_values() -> None:
    probe = parse_probe(
        {
            "format": {"duration": "NaN"},
            "streams": [{"codec_type": "video"}, {"codec_type": "data"}],
        }
    )
    assert (probe.audio_streams, probe.video_streams, probe.duration_seconds) == (0, 1, None)
    assert parse_probe({}).format_names == frozenset()
    assert parse_probe({"format": {"duration": "-5"}}).duration_seconds is None


def test_content_disposition_cannot_inject_headers() -> None:
    value = content_disposition('evil"\r\nSet-Cookie: x=1\\..\\/रिकॉर्डिंग.wav')
    assert "\r" not in value
    assert "\n" not in value
    assert value.startswith('inline; filename="')
    assert value.count('"') == 2
    assert "filename*=UTF-8''" in value
    assert content_disposition(None) == "inline"


def test_backoff_grows_and_is_capped() -> None:
    assert 24 <= backoff_seconds(1) <= 36
    assert 48 <= backoff_seconds(2) <= 72
    assert all(backoff_seconds(n) <= 900 * 1.2 for n in range(1, 30))


def test_storage_keys_are_built_by_the_server() -> None:
    org, rec = uuid.uuid4(), uuid.uuid4()
    from datetime import UTC, datetime

    assert staging_key(org, rec, "wav") == f"org/{org}/uploads/{rec}.wav"
    assert final_key(org, rec, "mp3", datetime(2026, 3, 9, tzinfo=UTC)) == (
        f"org/{org}/recordings/2026/03/{rec}.mp3"
    )


BASE = {
    "agent_id": str(uuid.uuid4()),
    "file_name": "call.wav",
    "size_bytes": 1000,
    "direction": "inbound",
    "consent_confirmed": True,
    "consent_statement_version": CONSENT_STATEMENT_VERSION,
}


def test_upload_request_cleans_names_and_tags() -> None:
    req = UploadCreateRequest.model_validate(
        {
            **BASE,
            "file_name": "C:\\\\Users\\\\x\\\\Call 1.wav",
            "tags": [" Billing ", "billing", "VIP  customer"],
        }
    )
    assert req.file_name == "Call 1.wav"
    assert req.tags == ["billing", "vip customer"]


@pytest.mark.parametrize(
    "bad",
    [
        {"consent_confirmed": False},
        {"customer_ref": "9876543210"},
        {"customer_ref": "+44 20 7946 0958"},
        {"customer_ref": "a@b.co"},
        {"customer_ref": "has space"},
        {"size_bytes": 0},
        {"size_bytes": 6 * 1024**3},
        {"language": "xx"},
        {"tags": ["ok"] * 21},
        {"tags": ["<script>"]},
        {"unexpected": 1},
    ],
)
def test_upload_request_rejects(bad: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        UploadCreateRequest.model_validate({**BASE, **bad})


def test_customer_reference_accepts_crm_ids() -> None:
    for ref in ("CRM-1042", "TKT/2026/77", "acct:551", "12345"):
        assert UploadCreateRequest.model_validate({**BASE, "customer_ref": ref}).customer_ref == ref


def _principal(roles: set[str], **extra: object) -> Principal:
    return Principal(
        user_id=uuid.uuid4(),
        organization_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        email="x@example.com",
        full_name="X",
        is_platform_admin=False,
        roles=frozenset(roles),
        permissions=frozenset(),
        **extra,  # type: ignore[arg-type]
    )


def test_call_scope_by_role() -> None:
    assert scope_filter(_principal({"org_admin"})) is None
    agent = _principal({"agent"})
    sql = str(scope_filter(agent).compile(compile_kwargs={"literal_binds": True}))  # type: ignore[union-attr]
    assert "agent_id" in sql
    assert "team_id" not in sql
    team = uuid.uuid4()
    supervisor = _principal({"supervisor"}, supervised_team_ids=frozenset({team}))
    sql = str(scope_filter(supervisor).compile(compile_kwargs={"literal_binds": True}))  # type: ignore[union-attr]
    assert "agent_id" in sql
    assert "team_id" in sql
