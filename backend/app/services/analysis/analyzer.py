"""Running the analysis model on a transcript, and storing the result (Phase 7).

1. Prepare the transcript (numbered lines, fenced as untrusted input, size check).
2. Ask the model for JSON matching ``CallAnalysis``.
3. Validate the answer. A malformed or inconsistent answer raises ``AnalysisOutputError``,
   which carries the validation errors for the one repair attempt the job makes (7.11).
4. Verify every piece of evidence against the transcript (AI-11) and apply each section's
   speaker rule (e.g. customer sentiment can only be shown by customer lines). Evidence that
   fails is dropped and listed with its reason; it is never shown as support.
5. ``store_insight`` saves the result, replacing any earlier analysis of the call.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from pydantic import ValidationError
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.integrations.llm.base import (
    LLMOutputError,
    LLMProvider,
    LLMResult,
    LLMUsage,
    cost_usd_micros,
)
from app.models import AIInsight, Call, Transcript
from app.schemas.ai import AnalysisProfile
from app.schemas.organization import DEFAULT_INTENTS
from app.services.analysis.agent_metrics import compute_agent_metrics
from app.services.analysis.evidence import CheckedEvidence, Evidence, check_all
from app.services.analysis.facts import unverified_numbers
from app.services.analysis.phrases import find_tracked_phrases
from app.services.analysis.prompt import (
    PROMPT_VERSION,
    build_request,
    instructions_tokens,
    repair_request,
)
from app.services.analysis.schema import OTHER_INTENT, CallAnalysis
from app.services.analysis.transcript import SegmentLine, prepare_transcript

CUSTOMER_LINES = frozenset({"customer", "unknown"})
AGENT_LINES = frozenset({"agent", "unknown"})
MAX_KEYWORDS = 50


@dataclass(frozen=True, slots=True)
class AnalysisContext:
    """The organization's analysis settings (from OrganizationSettings)."""

    intents: list[str] = field(default_factory=lambda: list(DEFAULT_INTENTS))
    tracked_phrases: list[str] = field(default_factory=list)


class AnalysisOutputError(Exception):
    """The model's JSON doesn't satisfy the schema (or its consistency rules)."""

    def __init__(self, message: str, raw_text: str, errors: list[str]) -> None:
        super().__init__(message)
        self.raw_text = raw_text
        self.errors = errors


@dataclass(slots=True)
class EvidenceReport:
    kept: list[dict[str, Any]] = field(default_factory=list)
    dropped: list[dict[str, Any]] = field(default_factory=list)
    checked: int = 0


@dataclass(frozen=True, slots=True)
class AnalysisOutcome:
    analysis: CallAnalysis
    result: dict[str, Any]  # what is stored: the analysis with verified evidence only
    evidence_checked: int
    evidence_dropped: int
    usage: LLMUsage
    model: str
    latency_ms: int
    cost_usd_micros: int | None
    is_test: bool


def _verify(
    report: EvidenceReport,
    section: str,
    items: list[Evidence],
    segments: dict[int, SegmentLine],
    *,
    speakers: frozenset[str] | None = None,
) -> list[dict[str, Any]]:
    """Check ``items``; record dropped ones in ``report``; return the verified ones to store."""
    verified, dropped = check_all(items, segments)
    kept: list[CheckedEvidence] = []
    for item in verified:
        if speakers is not None and item.speaker not in speakers:
            dropped.append(
                CheckedEvidence(
                    item.segment, item.quote, False, "wrong_speaker", item.speaker, item.start_ms
                )
            )
        else:
            kept.append(item)
    report.checked += len(items)
    report.dropped.extend(
        {"section": section, "segment": d.segment, "quote": d.quote, "reason": d.reason}
        for d in dropped
    )
    return [
        {"segment": k.segment, "quote": k.quote, "speaker": k.speaker, "start_ms": k.start_ms}
        for k in kept
    ]


def _validation_errors(exc: ValidationError) -> list[str]:
    return [
        f"{'.'.join(str(p) for p in error['loc']) or 'answer'}: {error['msg']}"
        for error in exc.errors()[:20]
    ]


def _summary(
    report: EvidenceReport, analysis: CallAnalysis, segments: dict[int, SegmentLine]
) -> dict[str, Any]:
    """Key points keep only line numbers that exist; numbers not said in the call are flagged."""
    summary = analysis.summary
    points = []
    for point in summary.key_points:
        report.checked += len(point.segments)
        kept = [n for n in point.segments if n in segments]
        report.dropped.extend(
            {"section": "summary", "segment": n, "quote": "", "reason": "segment_not_found"}
            for n in point.segments
            if n not in segments
        )
        points.append({"point": point.point, "segments": kept})
    texts = [summary.short, summary.detailed, *(p.point for p in summary.key_points)]
    return {
        "short": summary.short,
        "detailed": summary.detailed,
        "key_points": points,
        "unverified_numbers": unverified_numbers(texts, (line.text for line in segments.values())),
    }


def _outcome(
    report: EvidenceReport, analysis: CallAnalysis, segments: dict[int, SegmentLine]
) -> dict[str, Any]:
    outcome = analysis.outcome
    items = []
    for item in outcome.action_items:
        report.checked += len(item.segments)
        report.dropped.extend(
            {"section": "outcome", "segment": n, "quote": "", "reason": "segment_not_found"}
            for n in item.segments
            if n not in segments
        )
        items.append(
            {
                "description": item.description,
                "owner": item.owner,
                "due": item.due,
                "segments": [n for n in item.segments if n in segments],
            }
        )

    escalation = outcome.escalation
    escalation_evidence = _verify(report, "escalation", escalation.evidence, segments)
    claimed = escalation.kind != "none"
    # Detected only with verified evidence; otherwise kept as an unconfirmed claim.
    detected = claimed and bool(escalation_evidence)

    issues = []
    for issue in outcome.issues:
        evidence = _verify(report, "issues", issue.evidence, segments, speakers=CUSTOMER_LINES)
        if evidence:
            issues.append(
                {"kind": issue.kind, "description": issue.description, "evidence": evidence}
            )
        else:  # never counted as a complaint or objection without support in the transcript
            report.dropped.append(
                {
                    "section": "issues",
                    "segment": None,
                    "quote": issue.description,
                    "reason": "issue_without_verified_evidence",
                }
            )

    texts = [text for item in outcome.action_items for text in (item.due, item.description)]
    return {
        "resolution": outcome.resolution,
        "resolution_rationale": outcome.resolution_rationale,
        # Follow-up is needed whenever the agent or the company still owes an action.
        "follow_up_required": outcome.follow_up_required
        or any(i["owner"] in ("agent", "company") for i in items),
        "action_items": items,
        "escalation": {
            "kind": escalation.kind,
            "detected": detected,
            "unconfirmed_claim": claimed and not detected,
            "reason": escalation.reason,
            "evidence": escalation_evidence,
        },
        "issues": issues,
        "unverified_numbers": unverified_numbers(texts, (line.text for line in segments.values())),
    }


def _agent(
    report: EvidenceReport, analysis: CallAnalysis, segments: dict[int, SegmentLine]
) -> dict[str, Any]:
    conduct = analysis.agent

    def observations(kind: str, items: list[Any]) -> list[dict[str, Any]]:
        kept = []
        for item in items:
            evidence = _verify(report, "agent", item.evidence, segments, speakers=AGENT_LINES)
            if evidence:
                kept.append({"point": item.point, "evidence": evidence})
            else:  # feedback about the agent must be grounded in what the agent said
                report.dropped.append(
                    {
                        "section": "agent",
                        "segment": None,
                        "quote": item.point,
                        "reason": f"{kind}_without_verified_evidence",
                    }
                )
        return kept

    return {
        "tone": conduct.tone,
        "tone_rationale": conduct.tone_rationale,
        "empathy": conduct.empathy,
        "clarity": conduct.clarity,
        "strengths": observations("strength", conduct.strengths),
        "improvements": observations("improvement", conduct.improvements),
        # Measured from the transcript by code, not by the model.
        "metrics": compute_agent_metrics(list(segments.values())),
    }


def _keywords(analysis: CallAnalysis) -> list[str]:
    """Normalized, de-duplicated keywords for the filterable column."""
    seen: dict[str, None] = {}
    for term in [*analysis.intent.keywords, *analysis.intent.topics]:
        key = " ".join(term.casefold().split())[:64]
        if key:
            seen.setdefault(key, None)
    return list(seen)[:MAX_KEYWORDS]


def _parse(answer: LLMResult, context: AnalysisContext) -> CallAnalysis:
    try:
        analysis = CallAnalysis.model_validate(answer.content)
    except ValidationError as exc:
        errors = _validation_errors(exc)
        raise AnalysisOutputError(
            "The model's answer didn't match the analysis format.", answer.raw_text, errors
        ) from exc
    allowed = {*context.intents, OTHER_INTENT}
    unknown = [i for i in [analysis.intent.primary, *analysis.intent.secondary] if i not in allowed]
    if unknown:
        raise AnalysisOutputError(
            "The model chose an intent that isn't in the organization's list.",
            answer.raw_text,
            [f"intent: {i!r} is not one of {sorted(allowed)}" for i in unknown],
        )
    return analysis


async def analyze_transcript(
    segments: list[SegmentLine],
    profile: AnalysisProfile,
    provider: LLMProvider,
    context: AnalysisContext | None = None,
    *,
    repair: bool = True,
) -> AnalysisOutcome:
    """Analyse once; if the answer is unusable, ask once more with the exact problems listed
    (``repair``). A second unusable answer raises: the job then records why it failed."""
    context = context or AnalysisContext()
    prepared = prepare_transcript(
        segments, profile, instructions_tokens=instructions_tokens(context.intents)
    )
    request = build_request(prepared, context.intents)
    input_tokens = output_tokens = latency_ms = 0
    repaired = False
    try:
        answer = await provider.generate(request)
        input_tokens, output_tokens = answer.usage.input_tokens, answer.usage.output_tokens
        latency_ms = answer.latency_ms
        analysis = _parse(answer, context)
    except (AnalysisOutputError, LLMOutputError) as first:
        if not repair:
            raise
        if isinstance(first, LLMOutputError) and first.usage is not None:
            input_tokens += first.usage.input_tokens  # the unusable answer was still billed
            output_tokens += first.usage.output_tokens
        errors = first.errors if isinstance(first, AnalysisOutputError) else [str(first)]
        answer = await provider.generate(repair_request(request, first.raw_text, errors))
        input_tokens += answer.usage.input_tokens
        output_tokens += answer.usage.output_tokens
        latency_ms += answer.latency_ms
        analysis = _parse(answer, context)
        repaired = True
    usage = LLMUsage(input_tokens, output_tokens)

    report = EvidenceReport()
    sentiment = analysis.sentiment.model_dump(exclude={"evidence"})
    sentiment["evidence"] = _verify(
        report, "sentiment", analysis.sentiment.evidence, prepared.segments, speakers=CUSTOMER_LINES
    )
    intent = analysis.intent.model_dump(exclude={"evidence"})
    intent["evidence"] = _verify(
        report, "intent", analysis.intent.evidence, prepared.segments, speakers=CUSTOMER_LINES
    )
    result: dict[str, Any] = {
        "summary": _summary(report, analysis, prepared.segments),
        "outcome": _outcome(report, analysis, prepared.segments),
        "agent": _agent(report, analysis, prepared.segments),
        "sentiment": sentiment,
        "intent": intent,
        # Found by code (exact whole-word matches), never by the model.
        "tracked_phrases": find_tracked_phrases(context.tracked_phrases, prepared.segments),
        "keywords": _keywords(analysis),
        "dropped_evidence": report.dropped,
        "repaired": repaired,
    }
    return AnalysisOutcome(
        analysis=analysis,
        result=result,
        evidence_checked=report.checked,
        evidence_dropped=len(report.dropped),
        usage=usage,
        model=answer.model,
        latency_ms=latency_ms,
        cost_usd_micros=cost_usd_micros(profile, usage),
        is_test=provider.is_test,
    )


async def store_insight(
    session: AsyncSession,
    *,
    call: Call,
    transcript: Transcript,
    outcome: AnalysisOutcome,
    profile: AnalysisProfile,
    provider_name: str,
) -> AIInsight:
    """Save the analysis in the caller's transaction, replacing any earlier one for the call."""
    await session.execute(delete(AIInsight).where(AIInsight.call_id == call.id))
    sentiment = outcome.analysis.sentiment
    insight = AIInsight(
        organization_id=call.organization_id,
        call_id=call.id,
        transcript_id=transcript.id,
        customer_sentiment=sentiment.overall,
        intent=outcome.analysis.intent.primary,
        resolution_status=outcome.result["outcome"]["resolution"],
        follow_up_required=outcome.result["outcome"]["follow_up_required"],
        escalation_detected=outcome.result["outcome"]["escalation"]["detected"],
        keywords=outcome.result["keywords"],
        sentiment_score=Decimal(str(sentiment.score)).quantize(Decimal("0.001")),
        result=outcome.result,
        evidence_checked=outcome.evidence_checked,
        evidence_dropped=outcome.evidence_dropped,
        provider=provider_name,
        model=outcome.model,
        profile=profile.name,
        prompt_version=PROMPT_VERSION,
        is_test_data=outcome.is_test,
        input_tokens=outcome.usage.input_tokens,
        output_tokens=outcome.usage.output_tokens,
        cost_usd_micros=outcome.cost_usd_micros,
        latency_ms=outcome.latency_ms,
    )
    session.add(insight)
    await session.flush()
    return insight
