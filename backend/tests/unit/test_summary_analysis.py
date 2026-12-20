"""Phase 7.7: call summaries, key-point line references, and the number check."""

from __future__ import annotations

from typing import Any

import pytest

from app.integrations.llm.mock import MockLLMProvider
from app.services.analysis.analyzer import AnalysisOutputError, analyze_transcript
from app.services.analysis.facts import numbers_in, unverified_numbers
from app.services.analysis.prompt import PROMPT_VERSION, build_request
from app.services.analysis.transcript import SegmentLine, prepare_transcript
from tests.unit.test_sentiment_analysis import LINES, PRICED, SUMMARY, ScriptedProvider, answer

BILLING = [
    SegmentLine(0, "agent", 0, "Thank you for calling. Can I have your order number?"),
    SegmentLine(1, "customer", 4_000, "It is 48213. I was charged ₹1,250 instead of 950."),
    SegmentLine(2, "agent", 9_000, "I see it. I will refund the difference by 25/12."),
    SegmentLine(3, "customer", 14_000, "Please call me at 10:30 tomorrow."),
]


def with_summary(**summary: Any) -> dict[str, Any]:
    content = answer(intent={"secondary": []})
    content["summary"] = {**SUMMARY, **summary}
    return content


# --- the number check ----------------------------------------------------------------------


def test_numbers_are_found_in_any_script() -> None:
    assert numbers_in("Refund of ₹1,250 by 25/12, ref 48213; 2 issues") == [
        "1,250",
        "25/12",
        "48213",
    ]
    assert numbers_in("राशि ४५० रुपये") == ["४५०"]
    assert numbers_in("మొత్తం ౪౫౦") == ["౪౫౦"]


@pytest.mark.parametrize(
    ("summary", "unverified"),
    [
        ("Charged 1250 instead of 950 on order 48213", []),  # separators don't matter
        ("Refund promised by 25/12; call back at 10:30", []),
        ("Charged ₹1,350 instead of 950", ["1,350"]),  # a wrong amount
        ("Order 48231 was refunded", ["48231"]),  # transposed digits
        ("The agent promised a refund within 48 hours", ["48"]),  # never said
        ("Customer has 3 issues", []),  # single digits are not checked
    ],
)
def test_numbers_must_have_been_said(summary: str, unverified: list[str]) -> None:
    assert unverified_numbers([summary], [line.text for line in BILLING]) == unverified


def test_indic_digits_match_ascii_digits() -> None:
    transcript = ["मुझसे ४५० रुपये ज़्यादा लिए गए", "బిల్లు ౧౨౦౦"]
    assert unverified_numbers(["Overcharged by 450; bill was 1200"], transcript) == []
    assert unverified_numbers(["Overcharged by 540"], transcript) == ["540"]


# --- the summary section -----------------------------------------------------------------------


async def test_summary_is_stored_with_verified_line_references() -> None:
    outcome = await analyze_transcript(LINES, PRICED, ScriptedProvider(with_summary()))
    summary = outcome.result["summary"]
    assert summary["short"].startswith("Customer upset")
    assert summary["key_points"] == [
        {"point": "The bill was wrong for the third time", "segments": [1]},
        {"point": "The agent corrected it and added a credit", "segments": [2]},
    ]
    assert summary["unverified_numbers"] == []


async def test_references_to_missing_lines_are_removed_and_recorded() -> None:
    provider = ScriptedProvider(
        with_summary(key_points=[{"point": "A refund was promised", "segments": [2, 17]}])
    )
    outcome = await analyze_transcript(LINES, PRICED, provider)
    assert outcome.result["summary"]["key_points"] == [
        {"point": "A refund was promised", "segments": [2]}
    ]
    assert {"section": "summary", "segment": 17, "quote": "", "reason": "segment_not_found"} in (
        outcome.result["dropped_evidence"]
    )


async def test_invented_numbers_are_flagged_not_hidden() -> None:
    provider = ScriptedProvider(
        with_summary(
            short="Customer was overcharged ₹1,350 on order 48213.",
            detailed="The agent promised a refund within 72 hours.",
            key_points=[{"point": "Call back at 10:30", "segments": [3]}],
        )
    )
    outcome = await analyze_transcript(BILLING, PRICED, provider)
    summary = outcome.result["summary"]
    assert summary["unverified_numbers"] == ["1,350", "72"]
    assert summary["short"] == "Customer was overcharged ₹1,350 on order 48213."  # kept, flagged


@pytest.mark.parametrize(
    "bad",
    [
        {"short": ""},
        {"short": "x" * 201},
        {"detailed": "y" * 1501},
        {"key_points": [{"point": "p", "segments": [1]}] * 6},
        {"key_points": [{"point": "p", "segments": [1, 2, 3, 4]}]},
        {"key_points": [{"point": "", "segments": []}]},
    ],
)
async def test_invalid_summaries_are_rejected(bad: dict[str, Any]) -> None:
    with pytest.raises(AnalysisOutputError) as caught:
        await analyze_transcript(LINES, PRICED, ScriptedProvider(with_summary(**bad)))
    assert any(e.startswith("summary") for e in caught.value.errors)


async def test_a_missing_summary_is_rejected() -> None:
    content = answer()
    del content["summary"]
    with pytest.raises(AnalysisOutputError):
        await analyze_transcript(LINES, PRICED, ScriptedProvider(content))


def test_prompt_asks_for_a_faithful_english_summary() -> None:
    request = build_request(prepare_transcript(LINES, PRICED, instructions_tokens=0), ["billing"])
    assert "Never add names, amounts, dates" in request.system
    assert "in English" in request.system
    assert "Summary" in request.schema["$defs"]
    assert PROMPT_VERSION == "2026-12-v5"


async def test_mock_summary_is_test_data() -> None:
    outcome = await analyze_transcript(LINES, PRICED, MockLLMProvider())
    summary = outcome.result["summary"]
    assert summary["short"].startswith("[Test analysis")
    assert summary["unverified_numbers"] == []
