"""Phase 7.8: resolution, follow-up and action items, escalation, complaints and objections."""

from __future__ import annotations

from typing import Any

import pytest

from app.integrations.llm.mock import MockLLMProvider
from app.services.analysis.analyzer import AnalysisOutputError, analyze_transcript
from app.services.analysis.prompt import build_request
from app.services.analysis.transcript import SegmentLine, prepare_transcript
from tests.unit.test_sentiment_analysis import OUTCOME, PRICED, ScriptedProvider, answer

CALL = [
    SegmentLine(0, "agent", 0, "Thank you for calling, how can I help?"),
    SegmentLine(
        1, "customer", 3_000, "My internet has been down for three days. This is unacceptable."
    ),
    SegmentLine(2, "agent", 8_000, "I can offer a 10% discount on next month."),
    SegmentLine(
        3, "customer", 12_000, "A discount is not enough, I want to speak to your manager."
    ),
    SegmentLine(4, "agent", 16_000, "I am transferring you to my supervisor now."),
    SegmentLine(5, "agent", 20_000, "A technician will visit you by Friday 25/12."),
]


def with_outcome(**outcome: Any) -> dict[str, Any]:
    content = answer(intent={"secondary": []})
    content["outcome"] = {**OUTCOME, **outcome}
    return content


async def analyze(**outcome: Any) -> dict[str, Any]:
    result = await analyze_transcript(CALL, PRICED, ScriptedProvider(with_outcome(**outcome)))
    return result.result


async def test_a_full_outcome() -> None:
    result = await analyze(
        resolution="partially_resolved",
        follow_up_required=True,
        action_items=[
            {
                "description": "Technician visit",
                "owner": "company",
                "due": "by Friday 25/12",
                "segments": [5],
            }
        ],
        escalation={
            "kind": "both",
            "reason": "The customer rejected the discount and asked for a manager",
            "evidence": [
                {"segment": 3, "quote": "I want to speak to your manager"},
                {"segment": 4, "quote": "transferring you to my supervisor"},
            ],
        },
        issues=[
            {
                "kind": "complaint",
                "description": "Internet down for three days",
                "evidence": [{"segment": 1, "quote": "My internet has been down for three days"}],
            },
            {
                "kind": "objection",
                "description": "Discount not enough",
                "evidence": [{"segment": 3, "quote": "A discount is not enough"}],
            },
        ],
    )
    outcome = result["outcome"]
    assert outcome["resolution"] == "partially_resolved"
    assert outcome["action_items"] == [
        {
            "description": "Technician visit",
            "owner": "company",
            "due": "by Friday 25/12",
            "segments": [5],
        }
    ]
    escalation = outcome["escalation"]
    assert (escalation["kind"], escalation["detected"], escalation["unconfirmed_claim"]) == (
        "both",
        True,
        False,
    )
    # Escalation evidence may come from either party.
    assert [(e["segment"], e["speaker"]) for e in escalation["evidence"]] == [
        (3, "customer"),
        (4, "agent"),
    ]
    assert [i["kind"] for i in outcome["issues"]] == ["complaint", "objection"]
    assert outcome["unverified_numbers"] == []
    # Nothing from the outcome sections was dropped (the shared sentiment sample quotes a
    # different transcript, so its evidence is rightly dropped here).
    outcome_sections = {"outcome", "escalation", "issues"}
    assert [d for d in result["dropped_evidence"] if d["section"] in outcome_sections] == []


async def test_follow_up_is_required_when_the_company_owes_an_action() -> None:
    result = await analyze(
        follow_up_required=False,  # the model said no, but the company still has to act
        action_items=[
            {"description": "Send a technician", "owner": "company", "due": "", "segments": [5]}
        ],
    )
    assert result["outcome"]["follow_up_required"] is True
    customer_only = await analyze(
        follow_up_required=False,
        action_items=[
            {"description": "Restart the router", "owner": "customer", "due": "", "segments": [1]}
        ],
    )
    assert customer_only["outcome"]["follow_up_required"] is False


async def test_an_escalation_without_verified_evidence_is_not_counted() -> None:
    result = await analyze(
        escalation={
            "kind": "requested",
            "reason": "Asked for a manager",
            "evidence": [
                {"segment": 3, "quote": "get me your boss right now"}
            ],  # not what was said
        }
    )
    escalation = result["outcome"]["escalation"]
    assert (escalation["detected"], escalation["unconfirmed_claim"]) == (False, True)
    assert escalation["evidence"] == []


async def test_issues_need_verified_customer_evidence() -> None:
    result = await analyze(
        issues=[
            # The agent's words can't show a customer complaint.
            {
                "kind": "complaint",
                "description": "Discount offered",
                "evidence": [{"segment": 2, "quote": "10% discount"}],
            },
            # Invented quote.
            {
                "kind": "complaint",
                "description": "Rude agent",
                "evidence": [{"segment": 1, "quote": "your agent was rude"}],
            },
            {
                "kind": "complaint",
                "description": "Outage",
                "evidence": [{"segment": 1, "quote": "down for three days"}],
            },
        ]
    )
    assert [i["description"] for i in result["outcome"]["issues"]] == ["Outage"]
    reasons = [(d["section"], d["reason"]) for d in result["dropped_evidence"]]
    assert reasons.count(("issues", "issue_without_verified_evidence")) == 2
    assert ("issues", "wrong_speaker") in reasons
    assert ("issues", "quote_not_in_segment") in reasons


async def test_action_item_lines_and_due_numbers_are_checked() -> None:
    result = await analyze(
        action_items=[
            {
                "description": "Technician visit",
                "owner": "company",
                "due": "by 27/12",
                "segments": [5, 42],
            }
        ]
    )
    outcome = result["outcome"]
    assert outcome["action_items"][0]["segments"] == [5]
    assert outcome["unverified_numbers"] == ["27/12"]  # the call said 25/12
    assert {
        "section": "outcome",
        "segment": 42,
        "quote": "",
        "reason": "segment_not_found",
    } in result["dropped_evidence"]


@pytest.mark.parametrize(
    "bad",
    [
        {"resolution": "fixed"},
        {"action_items": [{"description": "x", "owner": "manager", "due": "", "segments": []}]},
        {"action_items": [{"description": "", "owner": "agent", "due": "", "segments": []}]},
        {"escalation": {"kind": "maybe", "reason": "", "evidence": []}},
        {
            "issues": [{"kind": "complaint", "description": "No quote", "evidence": []}]
        },  # evidence required
        {
            "issues": [
                {"kind": "praise", "description": "x", "evidence": [{"segment": 1, "quote": "abc"}]}
            ]
        },
        {"action_items": [{"description": "a", "owner": "agent", "due": "", "segments": []}] * 11},
    ],
)
async def test_invalid_outcomes_are_rejected(bad: dict[str, Any]) -> None:
    with pytest.raises(AnalysisOutputError) as caught:
        await analyze_transcript(CALL, PRICED, ScriptedProvider(with_outcome(**bad)))
    assert any(e.startswith("outcome") for e in caught.value.errors)


def test_prompt_explains_the_outcome_fields() -> None:
    request = build_request(prepare_transcript(CALL, PRICED, instructions_tokens=0), ["billing"])
    assert "Outcome" in request.system
    assert "Only actions that were agreed or promised" in request.system
    assert "Outcome" in request.schema["$defs"]


async def test_mock_outcomes_are_consistent_test_data() -> None:
    outcome = (await analyze_transcript(CALL, PRICED, MockLLMProvider())).result["outcome"]
    assert outcome["issues"] == []  # its quotes are fake, so no issue survives
    assert outcome["escalation"]["detected"] is False
