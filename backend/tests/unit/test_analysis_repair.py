"""Phase 7.11: the one repair attempt for an unusable model answer."""

from __future__ import annotations

import json
from typing import Any

import pytest

from app.integrations.llm.base import LLMOutputError, LLMRequest, LLMResult, LLMUsage
from app.services.analysis.analyzer import AnalysisOutputError, analyze_transcript
from app.workers.dispatch import QUEUE_FOR_KIND
from tests.unit.test_sentiment_analysis import LINES, PRICED, answer


class SequenceProvider:
    """Answers each request with the next scripted reply (a dict, or an exception)."""

    name = "sequence"
    model = "sequence-model"
    is_test = False

    def __init__(self, *replies: dict[str, Any] | Exception) -> None:
        self.replies = list(replies)
        self.requests: list[LLMRequest] = []

    async def generate(self, request: LLMRequest) -> LLMResult:
        self.requests.append(request)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return LLMResult(reply, json.dumps(reply), LLMUsage(1_000, 200), "sequence-model", 10)


async def test_an_invalid_answer_is_repaired_once() -> None:
    bad = answer(overall="positive", score=-0.9)  # label and score contradict
    provider = SequenceProvider(bad, answer())
    outcome = await analyze_transcript(LINES, PRICED, provider)
    assert outcome.result["repaired"] is True
    assert len(provider.requests) == 2
    retry = provider.requests[1]
    assert "could not be used" in retry.user
    assert "positive sentiment needs a score of 0 or more" in retry.user  # the exact problem
    assert '"score": -0.9' in retry.user  # and the previous answer
    assert retry.system == provider.requests[0].system
    assert retry.schema == provider.requests[0].schema
    # Both attempts are paid for: tokens and cost add up.
    assert (outcome.usage.input_tokens, outcome.usage.output_tokens) == (2_000, 400)
    assert outcome.cost_usd_micros == 2_000 * 1 + 400 * 4


async def test_a_cut_off_answer_is_repaired_too() -> None:
    provider = SequenceProvider(
        LLMOutputError("The model's answer was cut off.", '{"summary": '), answer()
    )
    outcome = await analyze_transcript(LINES, PRICED, provider)
    assert outcome.result["repaired"] is True
    assert "cut off" in provider.requests[1].user


async def test_a_second_bad_answer_fails() -> None:
    bad = answer(overall="angry")
    provider = SequenceProvider(bad, bad)
    with pytest.raises(AnalysisOutputError):
        await analyze_transcript(LINES, PRICED, provider)
    assert len(provider.requests) == 2  # exactly one repair attempt, never more


async def test_good_answers_need_one_request_and_repair_can_be_off() -> None:
    provider = SequenceProvider(answer())
    outcome = await analyze_transcript(LINES, PRICED, provider)
    assert (outcome.result["repaired"], len(provider.requests)) == (False, 1)
    with pytest.raises(AnalysisOutputError):
        await analyze_transcript(LINES, PRICED, SequenceProvider(answer(trend="x")), repair=False)


def test_each_kind_of_work_has_its_own_queue() -> None:
    assert QUEUE_FOR_KIND == {
        "validate_recording": "default",
        "transcribe_call": "stt",
        "analyze_call": "llm",
        "evaluate_call": "llm",
    }
