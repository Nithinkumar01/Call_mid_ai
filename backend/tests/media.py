"""Real audio for tests.

WAV is generated in pure Python. Other formats are encoded with ffmpeg from that WAV, so the
tests exercise genuine files of each container, never hand-made stand-ins.
"""

from __future__ import annotations

import io
import math
import shutil
import struct
import subprocess
import wave
from functools import cache

ENCODERS = {
    "mp3": ["-c:a", "libmp3lame", "-b:a", "32k"],
    "ogg": ["-c:a", "libopus", "-b:a", "24k"],
    "flac": ["-c:a", "flac"],
    # A pipe can't be rewound, so MP4 must be written fragmented.
    "m4a": ["-c:a", "aac", "-b:a", "32k", "-movflags", "frag_keyframe+empty_moov"],
    "webm": ["-c:a", "libopus", "-b:a", "24k"],
}


def wav_bytes(
    seconds: float = 2.0, *, rate: int = 8000, channels: int = 1, tone: int = 440
) -> bytes:
    """A sine tone. ``tone`` changes the content (and so the hash) between test files."""
    frames = int(seconds * rate)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        samples = (int(12000 * math.sin(2 * math.pi * tone * n / rate)) for n in range(frames))
        w.writeframes(b"".join(struct.pack("<h", s) * channels for s in samples))
    return buf.getvalue()


def require_ffmpeg() -> str:
    path = shutil.which("ffmpeg")
    if path is None:
        raise RuntimeError(
            "ffmpeg/ffprobe are required for the recording tests: sudo apt install -y ffmpeg"
        )
    return path


@cache
def encoded(fmt: str, seconds: float = 2.0, tone: int = 440) -> bytes:
    ffmpeg = require_ffmpeg()
    result = subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-f",
            "wav",
            "-i",
            "pipe:0",
            *ENCODERS[fmt],
            "-f",
            {"m4a": "ipod", "ogg": "ogg"}.get(fmt, fmt),
            "pipe:1",
        ],
        input=wav_bytes(seconds, tone=tone),
        capture_output=True,
        check=True,
    )
    return result.stdout


def stereo_wav_bytes(seconds: float = 2.0, *, rate: int = 8000) -> bytes:
    """Left and right channels carry different tones, like agent and customer lines."""
    frames = int(seconds * rate)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(
            b"".join(
                struct.pack(
                    "<hh",
                    int(9000 * math.sin(2 * math.pi * 300 * n / rate)),
                    int(9000 * math.sin(2 * math.pi * 650 * n / rate)),
                )
                for n in range(frames)
            )
        )
    return buf.getvalue()
