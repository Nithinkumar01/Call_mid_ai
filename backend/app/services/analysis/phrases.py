"""Tracked phrases (AI-05): found by code, not by the AI model.

The organization lists phrases to watch for ("cancel my account", a required greeting). Each one
is matched against every transcript line as whole words, ignoring case, spacing, punctuation and
Unicode form (the same normalization as evidence checking). The result is exact and
reproducible: the same transcript always gives the same matches, and nothing is invented.
"""

from __future__ import annotations

from typing import Any

from app.services.analysis.evidence import normalize
from app.services.analysis.transcript import SegmentLine


def _occurrences(needle: list[str], words: list[str]) -> int:
    """How many times the word sequence ``needle`` appears in ``words`` (repeats counted)."""
    n = len(needle)
    return sum(1 for i in range(len(words) - n + 1) if words[i : i + n] == needle)


def find_tracked_phrases(
    phrases: list[str], segments: dict[int, SegmentLine]
) -> list[dict[str, Any]]:
    """For each phrase: how often it was said, on which lines, and by whom."""
    lines = [(idx, line, normalize(line.text).split()) for idx, line in sorted(segments.items())]
    found: list[dict[str, Any]] = []
    for phrase in phrases:
        needle = normalize(phrase).split()
        if not needle:
            continue
        hits = [
            (idx, line, count)
            for idx, line, words in lines
            if (count := _occurrences(needle, words))
        ]
        by_speaker: dict[str, int] = {}
        for _, line, count in hits:
            by_speaker[line.speaker] = by_speaker.get(line.speaker, 0) + count
        found.append(
            {
                "phrase": phrase,
                "count": sum(count for *_, count in hits),
                "segments": [idx for idx, *_ in hits],
                "first_at_ms": hits[0][1].start_ms if hits else None,
                "by_speaker": by_speaker,
            }
        )
    return found
