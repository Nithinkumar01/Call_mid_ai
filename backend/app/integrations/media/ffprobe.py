"""Audio inspection with ffprobe (REC-03).

ffprobe reads the object through a short-lived signed URL, so the worker never downloads a
whole recording just to inspect it. A crafted upload must not be able to steer it, so it runs:

* without a shell, with a timeout;
* with input protocols limited to HTTP(S) (no ``file:``), so it can't read local files;
* with demuxers limited to the accepted audio containers, so playlist formats (HLS, concat,
  ...) that would make it fetch other files or URLs are refused.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from typing import Any

logger = logging.getLogger(__name__)

_PROTOCOLS = "http,https,tcp,tls,crypto"
_DEMUXERS = "wav,w64,mp3,mov,mp4,m4a,ogg,flac,matroska,webm"


class ProbeError(Exception):
    """ffprobe could not read the input as media (a permanent problem with the file)."""


class ProbeUnavailableError(Exception):
    """ffprobe could not run (missing binary, timeout): a transient, retryable problem."""


@dataclass(frozen=True, slots=True)
class AudioProbe:
    format_names: frozenset[str]
    codec: str | None
    channels: int | None
    sample_rate: int | None
    bit_rate: int | None
    duration_seconds: Decimal | None
    audio_streams: int
    video_streams: int


def _decimal(value: object) -> Decimal | None:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() and number >= 0 else None


def _int(value: object) -> int | None:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None


def parse_probe(payload: dict[str, Any]) -> AudioProbe:
    streams: list[dict[str, Any]] = payload.get("streams") or []
    fmt: dict[str, Any] = payload.get("format") or {}
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    # Cover art in MP3/M4A is reported as a video stream with this disposition; it isn't video.
    video = [
        s
        for s in streams
        if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")
    ]
    first = audio[0] if audio else {}
    duration = _decimal(fmt.get("duration")) or _decimal(first.get("duration"))
    return AudioProbe(
        format_names=frozenset(str(fmt.get("format_name", "")).split(",")) - {""},
        codec=first.get("codec_name"),
        channels=_int(first.get("channels")),
        sample_rate=_int(first.get("sample_rate")),
        bit_rate=_int(fmt.get("bit_rate")) or _int(first.get("bit_rate")),
        duration_seconds=duration.quantize(Decimal("0.001")) if duration is not None else None,
        audio_streams=len(audio),
        video_streams=len(video),
    )


async def _run(args: list[str], source: str, timeout_seconds: float) -> bytes:
    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError as exc:
        raise ProbeUnavailableError(f"ffprobe not found at {args[0]!r}") from exc
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout_seconds)
    except TimeoutError as exc:
        proc.kill()
        await proc.wait()
        raise ProbeUnavailableError("ffprobe timed out") from exc
    if proc.returncode != 0:
        lines = stderr.decode("utf-8", "replace").strip().splitlines()
        # Never let the signed URL into error messages: they are stored and shown to users.
        detail = (lines[-1] if lines else f"exit code {proc.returncode}").replace(source, "input")
        detail = detail[:300]
        # Network trouble reaching storage is transient; anything else means a bad file.
        if any(m in detail for m in ("Connection refused", "timed out", "Server returned 5")):
            raise ProbeUnavailableError(detail)
        raise ProbeError(detail)
    return stdout


def _base_args(ffprobe_path: str) -> list[str]:
    return [
        ffprobe_path,
        "-v",
        "error",
        "-protocol_whitelist",
        _PROTOCOLS,
        "-format_whitelist",
        _DEMUXERS,
    ]


async def _measure_duration(
    source: str, ffprobe_path: str, timeout_seconds: float
) -> Decimal | None:
    """Duration from the audio packets themselves, for files whose header has none (streamed
    FLAC, WebM from browser recorders). Reads the whole file, so it's only a fallback."""
    args = [
        *_base_args(ffprobe_path),
        "-select_streams",
        "a:0",
        "-show_entries",
        "packet=pts_time,duration_time",
        "-of",
        "compact=p=0:nk=1",
        source,
    ]
    end: Decimal | None = None
    for line in (await _run(args, source, timeout_seconds)).decode().splitlines():
        pts, _, dur = line.partition("|")
        start, length = _decimal(pts), _decimal(dur) or Decimal(0)
        if start is not None and (end is None or start + length > end):
            end = start + length
    return end.quantize(Decimal("0.001")) if end else None


async def probe_audio(source: str, *, ffprobe_path: str, timeout_seconds: float) -> AudioProbe:
    """Run ffprobe on ``source`` (an http(s) signed URL) and parse what it reports."""
    args = [
        *_base_args(ffprobe_path),
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        source,
    ]
    stdout = await _run(args, source, timeout_seconds)
    try:
        payload = json.loads(stdout or b"{}")
    except json.JSONDecodeError as exc:
        raise ProbeError("ffprobe returned unreadable output") from exc
    probe = parse_probe(payload)
    if probe.duration_seconds is None and probe.audio_streams:
        duration = await _measure_duration(source, ffprobe_path, timeout_seconds)
        probe = replace(probe, duration_seconds=duration)
    return probe
