"""Phase 7.6: intent (from the organization's list), topics, keywords, and tracked phrases
(found by code)."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from app.integrations.llm.mock import MockLLMProvider
from app.schemas.organization import DEFAULT_INTENTS, OrganizationSettings
from app.services.analysis.analyzer import AnalysisContext, AnalysisOutputError, analyze_transcript
from app.services.analysis.phrases import find_tracked_phrases
from app.services.analysis.prompt import build_request
from app.services.analysis.transcript import SegmentLine, prepare_transcript
from tests.unit.test_sentiment_analysis import LINES, PRICED, ScriptedProvider, answer

TELECOM = AnalysisContext(
    intents=["billing", "network_issue", "plan_change"],
    tracked_phrases=["Cancel my account", "thank you for calling", "credit"],
)
PHRASE_LINES = {
    0: SegmentLine(0, "agent", 0, "Thank you for calling Acme. How can I help?"),
    1: SegmentLine(1, "customer", 2_000, "I want to cancel my account, CANCEL my account!"),
    2: SegmentLine(2, "agent", 6_000, "I can offer a credit instead."),
    3: SegmentLine(3, "customer", 9_000, "A creditcard won't help; I said cancel my accounts."),
}


# --- organization settings ---------------------------------------------------------------------


def test_default_intents_and_phrases() -> None:
    settings = OrganizationSettings.model_validate({})
    assert settings.intent_taxonomy == DEFAULT_INTENTS
    assert settings.tracked_phrases == []


def test_intents_are_normalized_and_validated() -> None:
    settings = OrganizationSettings.model_validate(
        {"intent_taxonomy": ["Billing", "network issue", "plan-change", "billing"]}
    )
    assert settings.intent_taxonomy == ["billing", "network_issue", "plan_change"]
    for bad in (["other"], ["a"], ["has!symbol"], []):
        with pytest.raises(ValidationError):
            OrganizationSettings.model_validate({"intent_taxonomy": bad})


def test_tracked_phrases_are_validated() -> None:
    settings = OrganizationSettings.model_validate(
        {"tracked_phrases": ["  cancel   my account ", "cancel my account"]}
    )
    assert settings.tracked_phrases == ["cancel my account"]
    for bad in (["x"], ["y" * 81], ["p"] * 51):
        with pytest.raises(ValidationError):
            OrganizationSettings.model_validate({"tracked_phrases": bad})


# --- the schema is restricted to the organization's list ------------------------------------


def test_request_lists_only_the_organizations_intents() -> None:
    prepared = prepare_transcript(LINES, PRICED, instructions_tokens=0)
    request = build_request(prepared, TELECOM.intents)
    intent = request.schema["$defs"]["Intent"]["properties"]
    assert intent["primary"]["enum"] == ["billing", "network_issue", "plan_change", "other"]
    assert intent["secondary"]["items"]["enum"] == intent["primary"]["enum"]
    assert '"billing", "network_issue", "plan_change"' in request.system


async def test_intent_topics_keywords_and_evidence() -> None:
    provider = ScriptedProvider(answer(intent={"secondary": ["network_issue"]}))
    outcome = await analyze_transcript(LINES, PRICED, provider, TELECOM)
    intent = outcome.result["intent"]
    assert (intent["primary"], intent["secondary"], intent["confidence"]) == (
        "billing",
        ["network_issue"],
        "high",
    )
    assert [e["segment"] for e in intent["evidence"]] == [1]
    # Keywords: de-duplicated and case-folded, topics included, for the filterable column.
    assert outcome.result["keywords"] == ["bill", "credit", "wrong bill"]


async def test_intents_outside_the_list_are_rejected() -> None:
    for bad in ({"primary": "refund"}, {"secondary": ["refund"]}):
        provider = ScriptedProvider(answer(intent={**bad, "secondary": bad.get("secondary", [])}))
        with pytest.raises(AnalysisOutputError) as caught:
            await analyze_transcript(LINES, PRICED, provider, TELECOM)
        assert "refund" in caught.value.errors[0]


@pytest.mark.parametrize(
    ("intent", "error"),
    [
        ({"primary": "other", "other_description": ""}, "describe the reason"),
        ({"primary": "billing", "secondary": ["billing"]}, "secondary"),
        ({"confidence": "certain"}, "confidence"),
        ({"topics": ["t"] * 6}, "topics"),
        ({"keywords": ["k" * 41]}, "keywords"),
    ],
)
async def test_inconsistent_intents_are_rejected(intent: dict[str, Any], error: str) -> None:
    with pytest.raises(AnalysisOutputError) as caught:
        await analyze_transcript(LINES, PRICED, ScriptedProvider(answer(intent=intent)), TELECOM)
    assert any(error in e for e in caught.value.errors)


async def test_other_with_a_description_is_accepted() -> None:
    provider = ScriptedProvider(
        answer(
            intent={
                "primary": "other",
                "other_description": "Asked about job openings",
                "secondary": [],
            }
        )
    )
    outcome = await analyze_transcript(LINES, PRICED, provider, TELECOM)
    assert outcome.result["intent"]["other_description"] == "Asked about job openings"


async def test_intent_evidence_must_be_customer_lines() -> None:
    provider = ScriptedProvider(
        answer(
            intent={
                "evidence": [{"segment": 2, "quote": "I have corrected the bill"}],
                "secondary": [],
            }
        )
    )
    outcome = await analyze_transcript(LINES, PRICED, provider, TELECOM)
    assert outcome.result["intent"]["evidence"] == []
    assert {
        "section": "intent",
        "segment": 2,
        "quote": "I have corrected the bill",
        "reason": "wrong_speaker",
    } in (outcome.result["dropped_evidence"])


async def test_mock_picks_from_the_organizations_list() -> None:
    outcome = await analyze_transcript(LINES, PRICED, MockLLMProvider(), TELECOM)
    assert outcome.result["intent"]["primary"] in {*TELECOM.intents, "other"}


# --- tracked phrases (code, not AI) ---------------------------------------------------------------


def test_tracked_phrases_are_exact_whole_word_matches() -> None:
    found = {f["phrase"]: f for f in find_tracked_phrases(TELECOM.tracked_phrases, PHRASE_LINES)}
    cancel = found["Cancel my account"]
    assert cancel["count"] == 2  # twice in line 1; "accounts" in line 3 is a different word
    assert cancel["segments"] == [1]
    assert cancel["by_speaker"] == {"customer": 2}
    assert cancel["first_at_ms"] == 2_000
    greeting = found["thank you for calling"]
    assert (greeting["count"], greeting["by_speaker"]) == (1, {"agent": 1})
    credit = found["credit"]
    assert credit["segments"] == [2]  # "creditcard" is not "credit"


def test_phrases_never_said_are_reported_as_zero() -> None:
    [missing] = find_tracked_phrases(["data breach"], PHRASE_LINES)
    assert missing == {
        "phrase": "data breach",
        "count": 0,
        "segments": [],
        "first_at_ms": None,
        "by_speaker": {},
    }


def test_phrases_match_in_indic_scripts() -> None:
    lines = {0: SegmentLine(0, "customer", 0, "నా బిల్లు తప్పుగా ఉంది. నా బిల్లు!")}
    [found] = find_tracked_phrases(["నా బిల్లు"], lines)
    assert found["count"] == 2


async def test_tracked_phrases_are_in_the_result_even_with_the_mock() -> None:
    lines = list(PHRASE_LINES.values())
    outcome = await analyze_transcript(lines, PRICED, MockLLMProvider(), TELECOM)
    counts = {f["phrase"]: f["count"] for f in outcome.result["tracked_phrases"]}
    assert counts == {"Cancel my account": 2, "thank you for calling": 1, "credit": 1}
