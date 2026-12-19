"""Accepted audio and image formats, and content sniffing (REC-01, REC-03, ORG-01).

The file extension and the browser's content type are only *claims*. The server checks the
first bytes of the stored object (magic numbers) here, and the worker then runs ffprobe. A file
is accepted only when all three agree on the same format family.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class AudioFormat:
    family: str
    canonical_content_type: str  # what the upload must be sent as (it is part of the signature)
    content_types: frozenset[str]  # what browsers may report for this extension
    # Substrings expected in ffprobe's ``format.format_name`` for this family.
    ffprobe_names: frozenset[str]


def _fmt(family: str, canonical: str, others: set[str], names: set[str]) -> AudioFormat:
    return AudioFormat(family, canonical, frozenset({canonical, *others}), frozenset(names))


AUDIO_FORMATS: dict[str, AudioFormat] = {
    "wav": _fmt("wav", "audio/wav", {"audio/x-wav", "audio/wave", "audio/vnd.wave"}, {"wav"}),
    "mp3": _fmt("mp3", "audio/mpeg", {"audio/mp3", "audio/x-mpeg"}, {"mp3"}),
    "m4a": _fmt("mp4", "audio/mp4", {"audio/x-m4a", "audio/m4a"}, {"mp4", "m4a", "mov"}),
    "ogg": _fmt("ogg", "audio/ogg", {"audio/opus", "application/ogg"}, {"ogg"}),
    "opus": _fmt("ogg", "audio/ogg", {"audio/opus", "application/ogg"}, {"ogg"}),
    "flac": _fmt("flac", "audio/flac", {"audio/x-flac"}, {"flac"}),
    "webm": _fmt("webm", "audio/webm", {"video/webm"}, {"webm", "matroska"}),
}
# Browsers send these when they don't know the type; the extension then decides.
GENERIC_CONTENT_TYPES = frozenset({"", "application/octet-stream"})

# Enough for every signature below, including an ID3v2 header before an MP3/FLAC frame.
SNIFF_BYTES = 64


def audio_format_for(filename: str) -> tuple[str, AudioFormat] | None:
    """The accepted format for ``filename``'s extension, or ``None``."""
    _, dot, ext = filename.rpartition(".")
    if not dot:
        return None
    ext = ext.lower()
    fmt = AUDIO_FORMATS.get(ext)
    return (ext, fmt) if fmt else None


def sniff_audio_family(head: bytes) -> str | None:
    """Identify the container from its first bytes. ``None`` means "not a supported audio file"."""
    if len(head) >= 12 and head[:4] in (b"RIFF", b"RF64") and head[8:12] == b"WAVE":
        return "wav"
    if head[:4] == b"OggS":
        return "ogg"
    if head[:4] == b"fLaC":
        return "flac"
    if head[:4] == b"\x1a\x45\xdf\xa3":
        return "webm"  # EBML: WebM / Matroska; ffprobe decides which
    if len(head) >= 8 and head[4:8] == b"ftyp":
        return "mp4"
    if head[:3] == b"ID3":
        # An ID3v2 tag can precede MP3 frames, and (rarely) FLAC. ffprobe resolves FLAC-with-ID3.
        return "mp3"
    if len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0 and (head[1] & 0x06):
        return "mp3"  # MPEG audio frame sync, layer bits set (excludes raw AAC ADTS)
    return None


# --- Organization logo -------------------------------------------------------------------------

IMAGE_TYPES: dict[str, str] = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}


def sniff_image_type(head: bytes) -> str | None:
    """PNG, JPEG or WebP by signature. SVG is deliberately not accepted (it can carry script)."""
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if head[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return None
