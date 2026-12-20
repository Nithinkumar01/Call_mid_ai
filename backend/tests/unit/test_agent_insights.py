"""Phase 7.9: agent insights for one call: timing metrics (code) and conduct (AI, evidence)."""

from __future__ import annotations

from typing import Any

import pytest

from app.integrations.llm.mock import MockLLMProvider
from app.services.analysis.agent_metrics import compute_agent_metrics
from app.services.analysis.analyzer import AnalysisOutputError, analyze_transcript
from app.services.analysis.transcript import SegmentLine
from tests.unit.test_sentiment_analysis import AGENT, PRICED, ScriptedProvider, answer

# Hand-checked timeline (milliseconds):
#   A 0-4000 | C 4500-12000 (two lines) | A 13000-26000 (two lines) | silence 4 s |
#   C 30000-33000 | A 32500-36000 (starts before the customer finished: an interruption)
CALL = [
    SegmentLine(0, "agent", 0, "Thank you for calling how can I help", 4_000),
    SegmentLine(1, "customer", 4_500, "My bill is wrong again", 10_000),
    SegmentLine(2, "customer", 10_000, "and I am upset", 12_000),
    SegmentLine(3, "agent", 13_000, "I am sorry I will fix it", 20_000),
    SegmentLine(4, "agent", 20_000, "I have added a credit to your account", 26_000),
    SegmentLine(5, "customer", 30_000, "Thank you", 33_000),
    SegmentLine(6, "agent", 32_500, "You're welcome", 36_000),
]


# --- metrics measured by code ----------------------------------------------------------------


def test_metrics_match_the_hand_calculation() -> None:
    m = compute_agent_metrics(CALL)
    assert m["available"] is True
    assert m["duration_ms"] == 36_000
    assert m["talk_ms"] == {"agent": 20_500, "customer": 10_500}
    assert m["agent_talk_share"] == 0.661  # 20.5 s of 31 s
    assert m["turns"] == {"agent": 3, "customer": 2}
    assert m["longest_agent_monologue_ms"] == 13_000  # lines 3-4
    assert m["silences"] == {"count": 1, "total_ms": 4_000, "longest_ms": 4_000}
    assert m["agent_response_ms"] == {"average": 1_000, "longest": 1_000}
    assert m["agent_interruptions"] == 1
    assert m["agent_words_per_minute"] == 73  # 25 words in 20.5 s


def test_metrics_are_unavailable_rather_than_wrong() -> None:
    unknown = [SegmentLine(i, "unknown", i * 1000, "words here", i * 1000 + 900) for i in range(4)]
    assert compute_agent_metrics(unknown) == {"available": False, "reason": "speaker_roles_unknown"}
    agent_only = [SegmentLine(0, "agent", 0, "hello", 1_000)]
    assert compute_agent_metrics(agent_only)["reason"] == "speaker_roles_unknown"
    no_ends = [SegmentLine(s.idx, s.speaker, s.start_ms, s.text) for s in CALL]
    assert compute_agent_metrics(no_ends)["reason"] == "timestamps_unavailable"
    zero_length = [SegmentLine(s.idx, s.speaker, s.start_ms, s.text, s.start_ms) for s in CALL]
    assert compute_agent_metrics(zero_length)["reason"] == "timestamps_unavailable"
    assert compute_agent_metrics([])["available"] is False


def test_order_of_input_does_not_matter() -> None:
    assert compute_agent_metrics(list(reversed(CALL))) == compute_agent_metrics(CALL)


# --- conduct assessed by the model -----------------------------------------------------------


def with_agent(**agent: Any) -> dict[str, Any]:
    content = answer(intent={"secondary": []})
    content["agent"] = {**AGENT, **agent}
    return content


async def test_conduct_with_verified_agent_evidence_and_metrics() -> None:
    provider = ScriptedProvider(
        with_agent(
            strengths=[
                {"point": "Apologised", "evidence": [{"segment": 3, "quote": "I am sorry"}]}
            ],
            improvements=[
                {
                    "point": "Talked over the customer",
                    "evidence": [{"segment": 6, "quote": "You're welcome"}],
                }
            ],
        )
    )
    agent = (await analyze_transcript(CALL, PRICED, provider)).result["agent"]
    assert (agent["tone"], agent["empathy"], agent["clarity"]) == ("professional", "shown", "clear")
    assert [(e["segment"], e["speaker"]) for e in agent["strengths"][0]["evidence"]] == [
        (3, "agent")
    ]
    assert agent["improvements"][0]["point"] == "Talked over the customer"
    assert agent["metrics"]["agent_interruptions"] == 1  # computed, whatever the model says


async def test_feedback_needs_the_agents_own_words() -> None:
    provider = ScriptedProvider(
        with_agent(
            strengths=[
                # The customer's words can't show the agent's strength.
                {
                    "point": "Customer was thankful",
                    "evidence": [{"segment": 5, "quote": "Thank you"}],
                },
                {
                    "point": "Promised a refund",
                    "evidence": [{"segment": 4, "quote": "I will refund you"}],
                },
            ],
            improvements=[],
        )
    )
    outcome = await analyze_transcript(CALL, PRICED, provider)
    assert outcome.result["agent"]["strengths"] == []
    reasons = [
        (d["section"], d["reason"])
        for d in outcome.result["dropped_evidence"]
        if d["section"] == "agent"
    ]
    assert ("agent", "wrong_speaker") in reasons
    assert ("agent", "quote_not_in_segment") in reasons
    assert reasons.count(("agent", "strength_without_verified_evidence")) == 2


@pytest.mark.parametrize(
    "bad",
    [
        {"tone": "angry"},
        {"empathy": "some"},
        {"clarity": "ok"},
        {"strengths": [{"point": "Good", "evidence": []}]},  # evidence required
        {"improvements": [{"point": "x", "evidence": [{"segment": 3, "quote": "I am sorry"}]}] * 4},
    ],
)
async def test_invalid_conduct_is_rejected(bad: dict[str, Any]) -> None:
    with pytest.raises(AnalysisOutputError) as caught:
        await analyze_transcript(CALL, PRICED, ScriptedProvider(with_agent(**bad)))
    assert any(e.startswith("agent") for e in caught.value.errors)


async def test_mock_conduct_has_no_unsupported_feedback() -> None:
    agent = (await analyze_transcript(CALL, PRICED, MockLLMProvider())).result["agent"]
    assert agent["strengths"] == []
    assert agent["improvements"] == []
    assert agent["metrics"]["available"] is True  # real metrics even with the mock model
