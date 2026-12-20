"""Audio preparation for speech-to-text (STT-01, STT-05).

* Stereo calls are split into one mono stream per channel. In most contact-center recordings the
  agent and the customer are on separate channels, which gives exact speaker roles.
* Everything else is mixed down to mono.
* Audio is resampled to 16 kHz and encoded as compact MP3 (accepted by every provider), then cut
  into chunks that fit the provider's upload limit. ffmpeg records each chunk's exact start time,
  so segment timestamps can be shifted back onto the original call.

The input is a local copy of a recording that already passed validation. ffmpeg still runs
without a shell, with a timeout, and may only use local files.
"""

from __future__ import annotations

import asyncio
import csv
import math
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

SAMPLE_RATE = 16_000
BITRATE_KBPS = 32
CONTENT_TYPE = "audio/mpeg"


class AudioPrepError(Exception):
    """ffmpeg couldn't prepare the audio."""


@dataclass(frozen=True, slots=True)
class AudioChunk:
    path: Path
    channel: int | None  # 0 = left, 1 = right; None when mixed to mono
    offset: Decimal  # seconds from the start of the call
    duration: Decimal


def chunk_seconds(max_upload_mb: int, chunk_minutes: int) -> int:
    """The longest chunk that fits the provider's upload limit, with 10% headroom."""
    by_size = math.floor(max_upload_mb * 1024 * 1024 * 8 * 0.9 / (BITRATE_KBPS * 1000))
    return max(30, min(chunk_minutes * 60, by_size))


async def _ffmpeg(args: list[str], timeout_seconds: float) -> None:
    proc = await asyncio.create_subprocess_exec(
        *args,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout_seconds)
    except TimeoutError as exc:
        proc.kill()
        await proc.wait()
        raise AudioPrepError("ffmpeg timed out") from exc
    if proc.returncode != 0:
        lines = stderr.decode("utf-8", "replace").strip().splitlines()
        raise AudioPrepError(lines[-1][:300] if lines else f"ffmpeg exit code {proc.returncode}")


async def prepare_audio(
    source: Path,
    workdir: Path,
    *,
    split_channels: bool,
    max_chunk_seconds: int,
    ffmpeg_path: str = "ffmpeg",
    timeout_seconds: float = 600,
) -> list[AudioChunk]:
    streams: list[tuple[int | None, list[str]]] = (
        [(0, ["-af", "pan=mono|c0=c0"]), (1, ["-af", "pan=mono|c0=c1"])]
        if split_channels
        else [(None, ["-ac", "1"])]
    )
    chunks: list[AudioChunk] = []
    for channel, channel_args in streams:
        stem = f"ch{channel}" if channel is not None else "mono"
        listing = workdir / f"{stem}.csv"
        args = [
            ffmpeg_path,
            "-nostdin",
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-i",
            str(source),
            *channel_args,
            "-ar",
            str(SAMPLE_RATE),
            "-c:a",
            "libmp3lame",
            "-b:a",
            f"{BITRATE_KBPS}k",
            "-f",
            "segment",
            "-segment_time",
            str(max_chunk_seconds),
            "-reset_timestamps",
            "1",
            "-segment_list",
            str(listing),
            "-segment_list_type",
            "csv",
            str(workdir / f"{stem}_%03d.mp3"),
        ]
        await _ffmpeg(args, timeout_seconds)
        with listing.open(newline="") as handle:
            for row in csv.reader(handle):
                if len(row) < 3:
                    continue
                start, end = Decimal(row[1]), Decimal(row[2])
                if end - start <= Decimal("0.05"):
                    continue  # ffmpeg can emit an empty tail segment
                chunks.append(AudioChunk(workdir / row[0], channel, start, end - start))
    if not chunks:
        raise AudioPrepError("ffmpeg produced no audio")
    return chunks
