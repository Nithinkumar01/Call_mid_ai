"""Agent conversation metrics for one call, measured from the transcript by code (Phase 7.9).

No AI is involved: the numbers come from segment timestamps and speaker roles, so they are exact
for the transcript and reproducible. When the roles are unknown, or the timestamps aren't real,
the metrics are reported as unavailable with the reason, never as misleading numbers.

Aggregates across calls (averages, trends, comparisons) belong to the dashboards (Phase 9).
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass
from typing import Any

from app.services.analysis.transcript import SegmentLine

SILENCE_MS = 3_000  # a gap longer than this between lines counts as silence
AGENT, CUSTOMER = "agent", "customer"


@dataclass(frozen=True, slots=True)
class _Timed:
    speaker: str
    start: int
    end: int
    words: int


def _unavailable(reason: str) -> dict[str, Any]:
    return {"available": False, "reason": reason}


def compute_agent_metrics(segments: list[SegmentLine]) -> dict[str, Any]:
    lines = sorted(segments, key=lambda s: (s.start_ms, s.idx))
    speakers = {s.speaker for s in lines if s.text.strip()}
    if not lines or not {AGENT, CUSTOMER} <= speakers:
        return _unavailable("speaker_roles_unknown")
    timed = [
        _Timed(s.speaker, s.start_ms, max(s.end_ms, s.start_ms), len(s.text.split()))
        for s in lines
        if s.end_ms is not None
    ]
    if len(timed) != len(lines) or all(t.end == t.start for t in timed):
        return _unavailable("timestamps_unavailable")

    talk = {AGENT: 0, CUSTOMER: 0}
    words = {AGENT: 0, CUSTOMER: 0}
    for t in timed:
        if t.speaker in talk:
            talk[t.speaker] += t.end - t.start
            words[t.speaker] += t.words

    # Turns: runs of consecutive lines by the same speaker.
    runs: list[tuple[str, int, int]] = []  # (speaker, start, end)
    for t in timed:
        if runs and runs[-1][0] == t.speaker:
            speaker, start, end = runs[-1]
            runs[-1] = (speaker, start, max(end, t.end))
        else:
            runs.append((t.speaker, t.start, t.end))
    turns = {AGENT: 0, CUSTOMER: 0}
    for speaker, _, _ in runs:
        if speaker in turns:
            turns[speaker] += 1
    longest_monologue = max((end - start for sp, start, end in runs if sp == AGENT), default=0)

    # Silence between lines, agent response time, and the agent talking over the customer.
    silences: list[int] = []
    responses: list[int] = []
    interruptions = 0
    latest_end = timed[0].end
    for prev, cur in itertools.pairwise(runs):
        gap = cur[1] - prev[2]
        if prev[0] == CUSTOMER and cur[0] == AGENT:
            if gap < 0:
                interruptions += 1
            else:
                responses.append(gap)
    for prev_t, cur_t in itertools.pairwise(timed):
        latest_end = max(latest_end, prev_t.end)
        gap = cur_t.start - latest_end
        if gap > SILENCE_MS:
            silences.append(gap)

    total_talk = talk[AGENT] + talk[CUSTOMER]
    agent_minutes = talk[AGENT] / 60_000
    return {
        "available": True,
        "duration_ms": max(t.end for t in timed) - min(t.start for t in timed),
        "talk_ms": dict(talk),
        "agent_talk_share": round(talk[AGENT] / total_talk, 3) if total_talk else None,
        "turns": turns,
        "longest_agent_monologue_ms": longest_monologue,
        "silences": {
            "count": len(silences),
            "total_ms": sum(silences),
            "longest_ms": max(silences, default=0),
        },
        "agent_response_ms": {
            "average": round(sum(responses) / len(responses)) if responses else None,
            "longest": max(responses, default=None),
        },
        "agent_interruptions": interruptions,
        "agent_words_per_minute": round(words[AGENT] / agent_minutes) if agent_minutes else None,
    }
