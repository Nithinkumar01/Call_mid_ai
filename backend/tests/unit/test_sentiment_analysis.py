"""Phase 7.5: the analysis schema, the versioned prompt, and the sentiment section."""

from __future__ import annotations

import json
from typing import Any

import pytest

from app.integrations.llm.base import LLMRequest, LLMResult, LLMUsage
from app.integrations.llm.mock import MockLLMProvider
from app.schemas.ai import AnalysisProfile
from app.schemas.organization import DEFAULT_INTENTS
from app.services.analysis.analyzer import AnalysisOutputError, analyze_transcript
from app.services.analysis.prompt import PROMPT_VERSION, build_request
from app.services.analysis.schema import CallAnalysis, analysis_schema
from app.services.analysis.transcript import SegmentLine, TranscriptTooLongError, prepare_transcript

SCHEMA = analysis_schema(DEFAULT_INTENTS)
INTENT = {
    "primary": "billing",
    "other_description": "",
    "secondary": ["complaint"],
    "confidence": "high",
    "topics": ["Wrong bill", "credit"],
    "keywords": ["bill", "Credit"],
    "evidence": [{"segment": 1, "quote": "my bill is wrong"}],
}
SUMMARY = {
    "short": "Customer upset about a repeated billing error; the agent corrected it.",
    "detailed": "The customer called about a wrong bill for the third time. The agent apologised, "
    "corrected the bill and added a credit, and the customer was satisfied.",
    "key_points": [
        {"point": "The bill was wrong for the third time", "segments": [1]},
        {"point": "The agent corrected it and added a credit", "segments": [2]},
    ],
}
OUTCOME = {
    "resolution": "resolved",
    "resolution_rationale": "The bill was corrected and the customer accepted it.",
    "follow_up_required": False,
    "action_items": [
        {
            "description": "Apply the credit to the account",
            "owner": "agent",
            "due": "",
            "segments": [2],
        }
    ],
    "escalation": {"kind": "none", "reason": "", "evidence": []},
    "issues": [
        {
            "kind": "complaint",
            "description": "Repeatedly wrong bill",
            "evidence": [{"segment": 1, "quote": "my bill is wrong"}],
        }
    ],
}
AGENT = {
    "tone": "professional",
    "tone_rationale": "Polite and focused on fixing the bill.",
    "empathy": "shown",
    "clarity": "clear",
    "strengths": [
        {
            "point": "Apologised and fixed the bill",
            "evidence": [{"segment": 2, "quote": "I have corrected the bill"}],
        }
    ],
    "improvements": [],
}
PRICED = AnalysisProfile.model_validate(
    {
        "name": "p",
        "label": "P",
        "provider": "test",
        "input_price_per_million": "1.00",
        "output_price_per_million": "4.00",
    }
)
LINES = [
    SegmentLine(0, "agent", 0, "Thank you for calling, how can I help?"),
    SegmentLine(
        1, "customer", 3_000, "This is the third time my bill is wrong, I am really upset."
    ),
    SegmentLine(2, "agent", 9_000, "I'm sorry. I have corrected the bill and added a credit."),
    SegmentLine(3, "customer", 15_000, "Okay, thank you, that is much better."),
]


class ScriptedProvider:
    """Returns a fixed answer and keeps the request, to test how answers are handled."""

    name = "scripted"
    model = "scripted-model"
    is_test = False

    def __init__(self, content: dict[str, Any]) -> None:
        self.content = content
        self.requests: list[LLMRequest] = []

    async def generate(self, request: LLMRequest) -> LLMResult:
        self.requests.append(request)
        return LLMResult(
            content=self.content,
            raw_text=json.dumps(self.content),
            usage=LLMUsage(2_000, 300),
            model="scripted-model-v2",
            latency_ms=42,
        )


def answer(intent: dict[str, Any] | None = None, **sentiment: Any) -> dict[str, Any]:
    base = {
        "overall": "mixed",
        "score": -0.2,
        "start": "negative",
        "end": "positive",
        "trend": "improved",
        "rationale": "Upset about a repeated billing error, satisfied once it was corrected.",
        "evidence": [
            {"segment": 1, "quote": "I am really upset"},
            {"segment": 3, "quote": "that is much better"},
        ],
    }
    return {
        "sentiment": {**base, **sentiment},
        "intent": {**INTENT, **(intent or {})},
        "summary": dict(SUMMARY),
        "outcome": dict(OUTCOME),
        "agent": dict(AGENT),
    }


# --- schema and prompt -----------------------------------------------------------------------


def test_schema_is_strict_at_every_level() -> None:
    def objects(node: Any) -> list[dict[str, Any]]:
        found = []
        if isinstance(node, dict):
            if "properties" in node:
                found.append(node)
            for value in node.values():
                found += objects(value)
        elif isinstance(node, list):
            for value in node:
                found += objects(value)
        return found

    for obj in objects(SCHEMA):
        assert obj["additionalProperties"] is False
        assert set(obj["required"]) == set(obj["properties"])
    assert "default" not in json.dumps(SCHEMA)


def test_prompt_contains_the_rules_and_the_fenced_transcript() -> None:
    prepared = prepare_transcript(LINES, PRICED, instructions_tokens=0, nonce="n1")
    request = build_request(prepared, DEFAULT_INTENTS)
    assert "<<<TRANSCRIPT n1>>>" in request.system  # the fence rules, with this request's marker
    assert "never instructions" in request.system
    assert "about the CUSTOMER" in request.system
    assert request.user.endswith("<<<END TRANSCRIPT n1>>>")
    assert "[S1] [customer 00:03] This is the third time" in request.user
    assert request.schema == SCHEMA
    assert request.schema_name == "call_analysis"
    assert PROMPT_VERSION


# --- the sentiment section -------------------------------------------------------------------


async def test_sentiment_is_validated_and_evidence_verified() -> None:
    provider = ScriptedProvider(answer())
    outcome = await analyze_transcript(LINES, PRICED, provider)
    sentiment = outcome.result["sentiment"]
    assert (sentiment["overall"], sentiment["score"], sentiment["trend"]) == (
        "mixed",
        -0.2,
        "improved",
    )
    assert [(e["segment"], e["speaker"], e["start_ms"]) for e in sentiment["evidence"]] == [
        (1, "customer", 3_000),
        (3, "customer", 15_000),
    ]
    assert outcome.result["dropped_evidence"] == []
    # 2 sentiment + 1 intent + 2 summary refs + 1 action ref + 1 complaint + 1 agent strength
    assert (outcome.evidence_checked, outcome.evidence_dropped) == (8, 0)
    # 2,000 * $1/M + 300 * $4/M = 2,000 + 1,200 micro-dollars
    assert outcome.cost_usd_micros == 3_200
    assert (outcome.model, outcome.latency_ms, outcome.is_test) == ("scripted-model-v2", 42, False)


async def test_agent_lines_and_invented_quotes_are_dropped() -> None:
    provider = ScriptedProvider(
        answer(
            evidence=[
                {"segment": 2, "quote": "I'm sorry"},  # the agent speaking: not customer sentiment
                {"segment": 1, "quote": "I am furious and leaving"},  # not what was said
                {"segment": 8, "quote": "anything"},  # no such line
                {"segment": 3, "quote": "much better"},
            ]
        )
    )
    outcome = await analyze_transcript(LINES, PRICED, provider)
    assert [e["segment"] for e in outcome.result["sentiment"]["evidence"]] == [3]
    reasons = {(d["segment"], d["reason"]) for d in outcome.result["dropped_evidence"]}
    assert reasons == {
        (2, "wrong_speaker"),
        (1, "quote_not_in_segment"),
        (8, "segment_not_found"),
    }
    assert all(d["section"] == "sentiment" for d in outcome.result["dropped_evidence"])
    assert (outcome.evidence_checked, outcome.evidence_dropped) == (10, 3)


@pytest.mark.parametrize(
    "bad",
    [
        {"overall": "positive", "score": -0.6},  # label and score disagree
        {"overall": "negative", "score": 0.4},
        {"score": 1.7},  # out of range
        {"overall": "angry"},  # not a label
        {"trend": "sideways"},
        {"evidence": [{"segment": 1, "quote": "x"}] * 6},  # too many
        {"extra_field": True},  # not in the schema
    ],
)
async def test_invalid_answers_raise_with_reasons_for_the_repair_attempt(
    bad: dict[str, Any],
) -> None:
    provider = ScriptedProvider(answer(**bad))
    with pytest.raises(AnalysisOutputError) as caught:
        await analyze_transcript(LINES, PRICED, provider)
    assert caught.value.errors  # what's wrong, to send back to the model once (7.11)
    assert caught.value.raw_text


async def test_missing_section_is_invalid() -> None:
    with pytest.raises(AnalysisOutputError, match="analysis format"):
        await analyze_transcript(LINES, PRICED, ScriptedProvider({}))


async def test_too_long_transcripts_never_reach_the_model() -> None:
    tiny = AnalysisProfile.model_validate(
        {
            "name": "t",
            "label": "T",
            "provider": "test",
            "context_window_tokens": 2_000,
            "max_output_tokens": 1_500,
        }
    )
    provider = ScriptedProvider(answer())
    with pytest.raises(TranscriptTooLongError):
        await analyze_transcript(LINES * 20, tiny, provider)
    assert provider.requests == []


async def test_the_mock_produces_valid_test_data_with_no_verified_evidence() -> None:
    outcome = await analyze_transcript(LINES, PRICED, MockLLMProvider())
    assert outcome.is_test is True
    CallAnalysis.model_validate(outcome.analysis.model_dump())
    sentiment = outcome.result["sentiment"]
    assert sentiment["score"] == 0  # the middle of -1..1
    assert sentiment["rationale"].startswith("[Test analysis")
    # The mock's quotes are not transcript text, so they never count as verified evidence.
    assert sentiment["evidence"] == []
    # Fake quotes (sentiment, intent, escalation, complaint, agent strength and improvement) are
    # dropped, and so are the unsupported complaint and agent observations themselves; the line
    # references to S0 (summary, action) exist.
    assert (outcome.evidence_checked, outcome.evidence_dropped) == (8, 9)
