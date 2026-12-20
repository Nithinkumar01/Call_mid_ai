"""AI scoring of a call against a scorecard (QA-05, QA-06, QA-07).

The model judges each criterion; **code** decides the points and totals (``scoring.py``).

* The answer schema is built from the scorecard: every criterion exactly once, with only the
  results that criterion allows (no "partly met" for yes/no, N/A only where allowed) and points
  bounded by its maximum.
* The transcript is fenced as untrusted input, exactly as for analysis.
* Evidence is verified against the transcript (AI-11). A "met" or "partly met" judgement with
  no verified evidence becomes "insufficient evidence" (QA-06): the AI may not invent support.
  "Not met" may stand without a quote (absence can't be quoted), but on a critical criterion it
  sends the evaluation to human review, since it can zero or cap the whole score.
* One repair attempt for an unusable answer, as for analysis.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import ValidationError

from app.integrations.llm.base import (
    LLMOutputError,
    LLMProvider,
    LLMRequest,
    LLMResult,
    LLMUsage,
    cost_usd_micros,
)
from app.schemas.ai import AnalysisProfile
from app.schemas.qa import Criterion
from app.services.analysis.evidence import Evidence, check_all
from app.services.analysis.prompt import ROLE, repair_request
from app.services.analysis.transcript import SegmentLine, estimate_tokens, prepare_transcript
from app.services.qa.scoring import ScoreRuleError, Totals, criterion_points, totals

QA_PROMPT_VERSION = "2026-12-qa-v1"
NEEDS_EVIDENCE = frozenset({"met", "partially_met"})

QA_INSTRUCTIONS = """\
You are scoring this call against a quality scorecard. For EVERY criterion listed below, give:
- result: met, partially_met (scored criteria only), not_met, na (only where the criterion says
  N/A is allowed and it truly does not apply), or insufficient_evidence (the transcript doesn't
  show enough to judge). Never guess: prefer insufficient_evidence to an unsupported judgement.
- points: for a scored criterion, the points earned (0 up to its maximum; more than 0 if met,
  between 0 and the maximum if partially_met). For yes/no criteria and for na or
  insufficient_evidence, give 0; the system calculates the score.
- explanation: one or two sentences in English, based only on the transcript.
- evidence: up to 3 lines that support the result, with the S number and words copied exactly.
  A met or partially_met result needs evidence. A not_met result may have none when the point
  is that something didn't happen; say so in the explanation.
Criteria marked "compliance" are adherence indicators: describe what was said; never state that
the call was legally or regulatorily compliant.

The scorecard:
{criteria}"""


class EvaluationOutputError(Exception):
    def __init__(self, message: str, raw_text: str, errors: list[str]) -> None:
        super().__init__(message)
        self.raw_text = raw_text
        self.errors = errors


@dataclass(frozen=True, slots=True)
class ScoredCriterion:
    key: str
    result: str
    points: Decimal | None
    explanation: str
    evidence: list[dict[str, Any]]


@dataclass(frozen=True, slots=True)
class EvaluationOutcome:
    scores: list[ScoredCriterion]
    totals: Totals
    needs_review: bool
    usage: LLMUsage
    model: str
    cost_usd_micros: int | None
    is_test: bool
    evidence_dropped: int
    repaired: bool
    dropped: list[dict[str, Any]] = field(default_factory=list)


def allowed_results(criterion: Criterion) -> list[str]:
    results = ["met", "not_met", "insufficient_evidence"]
    if criterion.kind == "scored":
        results.insert(1, "partially_met")
    if criterion.allow_na:
        results.append("na")
    return results


def evaluation_schema(criteria: list[Criterion]) -> dict[str, Any]:
    evidence = {
        "type": "object",
        "properties": {
            "segment": {"type": "integer", "minimum": 0},
            "quote": {"type": "string", "maxLength": 300},
        },
        "required": ["segment", "quote"],
        "additionalProperties": False,
    }
    per_criterion = {
        c.key: {
            "type": "object",
            "properties": {
                "result": {"type": "string", "enum": allowed_results(c)},
                "points": {"type": "number", "minimum": 0, "maximum": c.max_points},
                "explanation": {"type": "string", "maxLength": 400},
                "evidence": {"type": "array", "maxItems": 3, "items": evidence},
            },
            "required": ["result", "points", "explanation", "evidence"],
            "additionalProperties": False,
        }
        for c in criteria
    }
    return {
        "type": "object",
        "properties": {
            "criteria": {
                "type": "object",
                "properties": per_criterion,
                "required": [c.key for c in criteria],
                "additionalProperties": False,
            }
        },
        "required": ["criteria"],
        "additionalProperties": False,
    }


def describe(criteria: list[Criterion]) -> str:
    lines = []
    for c in criteria:
        flags = [
            "yes/no" if c.kind == "yes_no" else f"scored 0-{c.max_points}",
            "N/A allowed" if c.allow_na else "N/A not allowed",
        ]
        if c.critical:
            flags.append("critical")
        if c.compliance:
            flags.append("compliance (adherence indicator)")
        text = f'- "{c.key}": {c.title} ({", ".join(flags)})'
        if c.description:
            text += f"\n  What it means: {c.description}"
        if c.guidance:
            text += f"\n  How to judge: {c.guidance}"
        lines.append(text)
    return "\n".join(lines)


def _parse(
    answer: LLMResult, criteria: list[Criterion], segments: dict[int, SegmentLine]
) -> tuple[list[ScoredCriterion], list[dict[str, Any]]]:
    data = answer.content.get("criteria")
    errors: list[str] = []
    if not isinstance(data, dict):
        raise EvaluationOutputError(
            "The answer has no criteria.", answer.raw_text, ["criteria: missing"]
        )
    scored: list[ScoredCriterion] = []
    dropped: list[dict[str, Any]] = []
    for c in criteria:
        item = data.get(c.key)
        if not isinstance(item, dict):
            errors.append(f"criteria.{c.key}: missing")
            continue
        result = item.get("result")
        if result not in allowed_results(c):
            errors.append(f"criteria.{c.key}.result: must be one of {allowed_results(c)}")
            continue
        try:
            raw_points = Decimal(str(item.get("points", 0)))
            items = [Evidence.model_validate(e) for e in item.get("evidence") or []][:3]
        except (InvalidOperation, ValidationError, TypeError):
            errors.append(f"criteria.{c.key}: invalid points or evidence")
            continue
        explanation = str(item.get("explanation") or "")[:400]
        verified, failed = check_all(items, segments)
        dropped.extend(
            {"criterion": c.key, "segment": d.segment, "quote": d.quote, "reason": d.reason}
            for d in failed
        )
        if result in NEEDS_EVIDENCE and not verified:
            dropped.append(
                {
                    "criterion": c.key,
                    "segment": None,
                    "quote": "",
                    "reason": f"{result}_without_verified_evidence",
                }
            )
            result = "insufficient_evidence"
            explanation = (
                explanation + " (No supporting quote was found in the transcript.)"
            ).strip()
        try:
            points = criterion_points(c, result, raw_points if c.kind == "scored" else None)
        except ScoreRuleError as exc:
            errors.append(str(exc))
            continue
        scored.append(
            ScoredCriterion(
                key=c.key,
                result=result,
                points=points,
                explanation=explanation,
                evidence=[
                    {
                        "segment": v.segment,
                        "quote": v.quote,
                        "speaker": v.speaker,
                        "start_ms": v.start_ms,
                    }
                    for v in verified
                ],
            )
        )
    extra = set(data) - {c.key for c in criteria}
    if extra:
        errors.append(f"criteria: unknown keys {sorted(extra)}")
    if errors:
        raise EvaluationOutputError(
            "The answer didn't follow the scorecard.", answer.raw_text, errors
        )
    return scored, dropped


async def evaluate_transcript(
    segments: list[SegmentLine],
    criteria: list[Criterion],
    *,
    critical_fail_mode: str,
    cap_percent: int | None,
    profile: AnalysisProfile,
    provider: LLMProvider,
) -> EvaluationOutcome:
    instructions = QA_INSTRUCTIONS.format(criteria=describe(criteria))
    schema = evaluation_schema(criteria)
    prepared = prepare_transcript(
        segments,
        profile,
        instructions_tokens=estimate_tokens(ROLE + instructions) + estimate_tokens(str(schema)),
    )
    request = LLMRequest(
        system="\n\n".join([ROLE, prepared.rules, instructions]),
        user=f"Score this call.\n\n{prepared.block}",
        schema=schema,
        schema_name="qa_evaluation",
    )
    input_tokens = output_tokens = 0
    repaired = False
    try:
        answer = await provider.generate(request)
        input_tokens, output_tokens = answer.usage.input_tokens, answer.usage.output_tokens
        scores, dropped = _parse(answer, criteria, prepared.segments)
    except (EvaluationOutputError, LLMOutputError) as first:
        if isinstance(first, LLMOutputError) and first.usage is not None:
            input_tokens += first.usage.input_tokens
            output_tokens += first.usage.output_tokens
        errors = first.errors if isinstance(first, EvaluationOutputError) else [str(first)]
        answer = await provider.generate(repair_request(request, first.raw_text, errors))
        input_tokens += answer.usage.input_tokens
        output_tokens += answer.usage.output_tokens
        scores, dropped = _parse(answer, criteria, prepared.segments)
        repaired = True

    by_key = {s.key: (s.result, s.points) for s in scores}
    computed = totals(
        criteria, by_key, critical_fail_mode=critical_fail_mode, cap_percent=cap_percent
    )
    unsupported_critical_fail = any(
        c.critical
        and by_key[c.key][0] == "not_met"
        and not next(s for s in scores if s.key == c.key).evidence
        for c in criteria
    )
    usage = LLMUsage(input_tokens, output_tokens)
    return EvaluationOutcome(
        scores=scores,
        totals=computed,
        needs_review=computed.undecided > 0 or unsupported_critical_fail,
        usage=usage,
        model=answer.model,
        cost_usd_micros=cost_usd_micros(profile, usage),
        is_test=provider.is_test,
        evidence_dropped=len(dropped),
        repaired=repaired,
        dropped=dropped,
    )
