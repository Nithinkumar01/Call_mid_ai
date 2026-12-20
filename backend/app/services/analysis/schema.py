"""What the analysis model must return (Module 7).

The Pydantic models here are the contract: the same definition becomes the strict JSON Schema
sent to the model (``model_json_schema``), and validates its answer. Each Phase 7 task adds a
section; ``PROMPT_VERSION`` in ``prompt.py`` changes with it, and every stored result records the
version that produced it (AI-12).

Results are AI-generated assessments, not verified facts; the UI labels them so.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.services.analysis.evidence import Evidence

SentimentLabel = Literal["positive", "neutral", "negative", "mixed"]
Trend = Literal["improved", "worsened", "unchanged"]
Confidence = Literal["high", "medium", "low"]
OTHER_INTENT = "other"
Term = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Sentiment(_Section):
    """The customer's sentiment over the call (AI-03)."""

    overall: SentimentLabel = Field(description="The customer's sentiment over the whole call")
    score: float = Field(ge=-1, le=1, description="-1 very negative, 0 neutral, 1 very positive")
    start: SentimentLabel = Field(description="The customer's sentiment at the start of the call")
    end: SentimentLabel = Field(description="The customer's sentiment at the end of the call")
    trend: Trend = Field(description="How the customer's sentiment changed from start to end")
    rationale: str = Field(max_length=300, description="One sentence explaining the assessment")
    evidence: list[Evidence] = Field(
        max_length=5, description="Customer lines that show the sentiment, quoted exactly"
    )

    @model_validator(mode="after")
    def _consistent(self) -> Sentiment:
        if self.overall == "positive" and self.score < 0:
            raise ValueError("a positive sentiment needs a score of 0 or more")
        if self.overall == "negative" and self.score > 0:
            raise ValueError("a negative sentiment needs a score of 0 or less")
        return self


class Intent(_Section):
    """Why the customer called (AI-02), plus topics and keywords (AI-05).

    ``primary`` and ``secondary`` must come from the organization's intent list (or "other");
    the schema sent to the model is restricted to that list (``analysis_schema``), and the
    analyzer checks the answer against it.
    """

    primary: str = Field(max_length=40, description="The main reason for the call")
    other_description: str = Field(
        max_length=100, description='When primary is "other": the reason in a few words, else ""'
    )
    secondary: list[str] = Field(max_length=3, description="Other reasons, if any")
    confidence: Confidence = Field(description="How clearly the transcript shows the intent")
    topics: list[Term] = Field(max_length=5, description="Main subjects discussed")
    keywords: list[Term] = Field(max_length=10, description="Important words or names")
    evidence: list[Evidence] = Field(
        max_length=3, description="Customer lines that show the reason for the call"
    )

    @model_validator(mode="after")
    def _consistent(self) -> Intent:
        if self.primary == OTHER_INTENT and not self.other_description.strip():
            raise ValueError('describe the reason when the intent is "other"')
        if self.primary in self.secondary:
            raise ValueError("the main intent can't also be a secondary intent")
        return self


class KeyPoint(_Section):
    point: str = Field(min_length=1, max_length=150, description="One thing that happened")
    segments: list[int] = Field(
        max_length=3, description="S numbers of the lines this point comes from"
    )


class Summary(_Section):
    """What happened on the call (AI-01)."""

    short: str = Field(
        min_length=1, max_length=200, description="One or two sentences for the call list"
    )
    detailed: str = Field(
        min_length=1, max_length=1500, description="A fuller account for the call page"
    )
    key_points: list[KeyPoint] = Field(max_length=5, description="The main things that happened")


Resolution = Literal["resolved", "unresolved", "partially_resolved", "unknown"]
Owner = Literal["agent", "customer", "company", "unknown"]
EscalationKind = Literal["none", "requested", "occurred", "both"]
IssueKind = Literal["complaint", "objection"]


class ActionItem(_Section):
    description: str = Field(min_length=1, max_length=200, description="What must be done")
    owner: Owner = Field(description="Who must do it")
    due: str = Field(
        max_length=60, description='When, only if it was said (e.g. "by Friday"), else ""'
    )
    segments: list[int] = Field(max_length=3, description="S numbers of the lines it comes from")


class Escalation(_Section):
    kind: EscalationKind = Field(
        description="none, requested (the customer asked), occurred (transferred or raised), both"
    )
    reason: str = Field(max_length=200, description='Why, if there was an escalation, else ""')
    evidence: list[Evidence] = Field(max_length=3, description="Lines that show the escalation")


class Issue(_Section):
    kind: IssueKind = Field(description="complaint (about a problem) or objection (to an offer)")
    description: str = Field(min_length=1, max_length=200, description="What it was about")
    evidence: list[Evidence] = Field(
        min_length=1, max_length=2, description="Customer lines that show it, quoted exactly"
    )


class Outcome(_Section):
    """How the call ended (AI-07), what happens next (AI-08), escalation (AI-09), and the
    customer's complaints and objections (AI-06)."""

    resolution: Resolution = Field(description="Was the customer's issue resolved on this call?")
    resolution_rationale: str = Field(max_length=300, description="One sentence explaining it")
    follow_up_required: bool = Field(description="Does anything still need to be done?")
    action_items: list[ActionItem] = Field(max_length=10, description="What must be done next")
    escalation: Escalation
    issues: list[Issue] = Field(max_length=10, description="Complaints and objections raised")


AgentTone = Literal["professional", "friendly", "neutral", "rushed", "impatient", "rude"]


class AgentObservation(_Section):
    point: str = Field(min_length=1, max_length=150, description="What the agent did")
    evidence: list[Evidence] = Field(
        min_length=1, max_length=2, description="Agent lines that show it, quoted exactly"
    )


class AgentConduct(_Section):
    """How the agent came across on this call (AI-04): descriptive feedback, not a score
    (QA scoring is Phase 8)."""

    tone: AgentTone = Field(description="The agent's tone over the call")
    tone_rationale: str = Field(max_length=200, description="One sentence explaining it")
    empathy: Literal["shown", "not_shown", "not_needed"] = Field(
        description="Did the agent acknowledge the customer's feelings when it mattered?"
    )
    clarity: Literal["clear", "mixed", "unclear"] = Field(
        description="Were the agent's explanations easy to follow?"
    )
    strengths: list[AgentObservation] = Field(max_length=3, description="What went well")
    improvements: list[AgentObservation] = Field(max_length=3, description="What could be better")


class CallAnalysis(_Section):
    """The whole answer."""

    sentiment: Sentiment
    intent: Intent
    summary: Summary
    outcome: Outcome
    agent: AgentConduct


def analysis_schema(intents: list[str]) -> dict[str, Any]:
    """The strict schema for one organization: intents restricted to its list plus "other"."""
    schema = strict_json_schema(CallAnalysis)
    allowed = [*intents, OTHER_INTENT]
    intent = schema["$defs"]["Intent"]["properties"]
    intent["primary"]["enum"] = allowed
    intent["secondary"]["items"]["enum"] = allowed
    return schema


def strict_json_schema(model: type[BaseModel]) -> dict[str, Any]:
    """``model``'s JSON Schema in the strict form structured-output APIs require: every
    property required and no additional properties, at every level."""
    schema = deepcopy(model.model_json_schema())

    def tighten(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("type") == "object" or "properties" in node:
                node["additionalProperties"] = False
                node["required"] = list(node.get("properties", {}))
            node.pop("default", None)
            for value in node.values():
                tighten(value)
        elif isinstance(node, list):
            for value in node:
                tighten(value)

    tighten(schema)
    return schema
