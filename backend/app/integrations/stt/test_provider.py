"""A deterministic stand-in provider for tests and development without an API key.

Its output is obviously not real ("[Test transcript …]"), the transcript is stored with
``is_test_data = true`` and the UI labels it. Settings refuse it outside development and test.
"""

from __future__ import annotations

from decimal import Decimal

from app.integrations.stt.base import STTRequest, STTResult, STTSegment

SEGMENT_SECONDS = Decimal(5)


class TestProvider:
    __test__ = False  # not a pytest test class
    name = "test"
    model = "test-transcriber"
    is_test = True

    def __init__(self, *, speakers: bool = True) -> None:
        self.speakers = speakers

    async def transcribe(self, request: STTRequest) -> STTResult:
        segments: list[STTSegment] = []
        start, n = Decimal(0), 0
        while start < request.duration:
            end = min(start + SEGMENT_SECONDS, request.duration)
            n += 1
            speaker = ("A" if n % 2 else "B") if self.speakers else None
            segments.append(
                STTSegment(
                    start, end, f"[Test transcript {n} — not real speech]", speaker, Decimal("0.9")
                )
            )
            start = end
        return STTResult(
            text=" ".join(s.text for s in segments),
            segments=segments,
            language=request.language_hint or "en",
            duration=request.duration,
        )
