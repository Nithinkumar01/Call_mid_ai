"""Phase 8: AI scoring against a scorecard (QA-05, QA-06, QA-07).

The model's answers are scripted; everything after them is real: the schema built from the
scorecard, evidence verification against the transcript, the downgrade of unsupported results
to "insufficient evidence", code-computed totals, and the single repair attempt.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

import pytest

from app.integrations.llm.base import LLMOutputError, LLMRequest, LLMResult, LLMUsage
from app.integrations.llm.mock import MockLLMProvider
from app.services.qa.evaluator import (
    EvaluationOutputError,
    allowed_results,
    evaluate_transcript,
    evaluation_schema,
)
from tests.unit.test_qa_scoring import ALL, DISCLOSURE, GREETING, SOLVED, UPSELL
from tests.unit.test_sentiment_analysis import LINES, PRICED


class Sequence:
    """Returns the scripted answers in turn (dicts, or strings for unusable JSON)."""

    name, model, is_test = "scripted", "scripted-model", False

    def __init__(self, *answers: dict[str, Any] | str) -> None:
        self.answers = list(answers)
        self.requests: list[LLMRequest] = []

    async def generate(self, request: LLMRequest) -> LLMResult:
        self.requests.append(request)
        content = self.answers.pop(0)
        if isinstance(content, str):
            raise LLMOutputError("not JSON", content, LLMUsage(100, 10))
        return LLMResult(
            content=content,
            raw_text=json.dumps(content),
            usage=LLMUsage(1_000, 200),
            model="scripted-model-v2",
            latency_ms=5,
        )


def item(result: str, points: float = 0, *evidence: tuple[int, str]) -> dict[str, Any]:
    return {
        "result": result,
        "points": points,
        "explanation": f"Judged {result}.",
        "evidence": [{"segment": s, "quote": q} for s, q in evidence],
    }


def good(**overrides: dict[str, Any]) -> dict[str, Any]:
    criteria = {
        "greeting": item("met", 0, (0, "Thank you for calling")),
        "solved": item("partially_met", 6, (2, "I have corrected the bill")),
        "disclosure": item("met", 0, (0, "how can I help")),
        "upsell": item("na"),
    }
    criteria.update(overrides)
    return {"criteria": criteria}


async def run(provider: Any, mode: str = "zero", cap: int | None = None) -> Any:
    return await evaluate_transcript(
        LINES, ALL, critical_fail_mode=mode, cap_percent=cap, profile=PRICED, provider=provider
    )


def test_the_schema_follows_the_scorecard() -> None:
    schema = evaluation_schema(ALL)
    per = schema["properties"]["criteria"]
    assert per["required"] == ["greeting", "solved", "disclosure", "upsell"]
    assert per["additionalProperties"] is False
    enum = {k: v["properties"]["result"]["enum"] for k, v in per["properties"].items()}
    assert "partially_met" not in enum["greeting"]  # yes/no
    assert "partially_met" in enum["solved"]
    assert "na" not in enum["solved"]
    assert "na" in enum["upsell"]
    assert per["properties"]["solved"]["properties"]["points"]["maximum"] == 10
    assert allowed_results(GREETING) == ["met", "not_met", "insufficient_evidence"]


async def test_a_good_answer_is_scored_by_code() -> None:
    provider = Sequence(good())
    outcome = await run(provider)
    by_key = {s.key: s for s in outcome.scores}
    assert by_key["greeting"].points == Decimal(5)
    assert by_key["solved"].points == Decimal("6.00")
    assert by_key["upsell"].points is None
    # 5 + 6 + 5 of 20 (upsell N/A is left out).
    assert (outcome.totals.points, outcome.totals.max_points, outcome.totals.percent) == (
        Decimal("16.00"),
        Decimal("20.00"),
        Decimal("80.00"),
    )
    assert outcome.needs_review is False
    assert by_key["greeting"].evidence == [
        {"segment": 0, "quote": "Thank you for calling", "speaker": "agent", "start_ms": 0}
    ]
    # $1/M in, $4/M out: 1,000 + 200*4 = 1,800 micro-dollars.
    assert outcome.cost_usd_micros == 1_800
    request = provider.requests[0]
    assert '"disclosure": Reads the recording disclosure' in request.system
    assert "adherence indicator" in request.system
    assert "Thank you for calling" in request.user  # the fenced transcript


async def test_unsupported_or_invented_evidence_becomes_insufficient_evidence() -> None:
    outcome = await run(
        Sequence(
            good(
                greeting=item("met", 0),  # no quote at all
                solved=item("met", 10, (2, "I refunded you twice")),  # not in the transcript
            )
        )
    )
    by_key = {s.key: s for s in outcome.scores}
    assert by_key["greeting"].result == "insufficient_evidence"
    assert by_key["solved"].result == "insufficient_evidence"
    assert by_key["solved"].evidence == []
    assert "No supporting quote" in by_key["solved"].explanation
    assert outcome.needs_review is True
    assert outcome.totals.undecided == 2
    assert outcome.evidence_dropped == 3  # the invented quote + two results without support
    assert outcome.totals.max_points == Decimal("5.00")  # only "disclosure" was decided


async def test_a_critical_failure_without_a_quote_needs_review() -> None:
    outcome = await run(Sequence(good(disclosure=item("not_met"))), mode="cap", cap=50)
    assert outcome.totals.critical_failed is True
    assert outcome.totals.percent == Decimal("50.00")  # 11/15 = 73%, capped at 50%
    assert outcome.needs_review is True  # absence can't be quoted: a person confirms it

    quoted = await run(
        Sequence(good(disclosure=item("not_met", 0, (0, "Thank you for calling")))), mode="zero"
    )
    assert quoted.totals.percent == Decimal("0.00")
    assert quoted.needs_review is False


async def test_one_repair_attempt_then_give_up() -> None:
    wrong = {"criteria": {"greeting": item("partially_met", 2)}}  # yes/no + missing criteria
    provider = Sequence(wrong, good())
    outcome = await run(provider)
    assert outcome.repaired is True
    repair = provider.requests[1].user
    assert "criteria.greeting.result" in repair
    assert "criteria.solved: missing" in repair
    assert (outcome.usage.input_tokens, outcome.usage.output_tokens) == (2_000, 400)

    # Unusable JSON counts its tokens too, and a second bad answer is final.
    provider = Sequence("not json {", wrong)
    with pytest.raises(EvaluationOutputError):
        await run(provider)
    assert len(provider.requests) == 2


async def test_out_of_range_points_and_unknown_keys_are_refused() -> None:
    too_many = good(solved=item("met", 25, (2, "I have corrected the bill")))
    with pytest.raises(EvaluationOutputError) as caught:
        await run(Sequence(too_many, too_many))
    assert any("solved" in e for e in caught.value.errors)

    extra = good()
    extra["criteria"]["bonus"] = item("met")
    with pytest.raises(EvaluationOutputError) as caught:
        await run(Sequence(extra, extra))
    assert any("unknown keys" in e for e in caught.value.errors)


async def test_the_mock_model_never_produces_supported_judgements() -> None:
    """The development mock returns schema-shaped placeholders without real quotes, so every
    "met" it gives is downgraded: mock output can't pass as a real assessment."""
    outcome = await run(MockLLMProvider())
    assert outcome.is_test is True
    for score in outcome.scores:
        assert score.result in {"insufficient_evidence", "not_met", "na"}
        assert score.evidence == []


def test_fixture_criteria_are_distinct() -> None:
    assert len({c.key for c in (GREETING, SOLVED, DISCLOSURE, UPSELL)}) == 4
