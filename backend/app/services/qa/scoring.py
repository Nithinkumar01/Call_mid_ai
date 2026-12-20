"""Scoring rules (QA-02, QA-03): computed by code, never by the model.

Per criterion:

* yes/no: met earns the full points, not met earns 0; "partly met" doesn't exist.
* scored: not met earns 0; met earns more than 0 and at most the maximum (the maximum if no points
  are given); partly met earns strictly between 0 and the maximum.
* N/A (only where the criterion allows it) and insufficient evidence earn no points and are left
  out of the maximum, so they neither help nor hurt the percentage. Insufficient evidence also
  marks the evaluation for human review.

Totals: points over the maximum of the criteria that were decided. A critical criterion that is
not met applies the scorecard's rule: the total becomes 0, or the percentage is capped.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from app.schemas.qa import Criterion

UNDECIDED = frozenset({"na", "insufficient_evidence"})
TWO = Decimal("0.01")


class ScoreRuleError(ValueError):
    """A result or points value the criterion doesn't allow."""


def criterion_points(criterion: Criterion, result: str, points: Decimal | None) -> Decimal | None:
    """The points ``result`` earns on ``criterion`` (None when undecided). Raises
    ``ScoreRuleError`` for combinations the rules forbid."""
    top = Decimal(criterion.max_points)
    if result == "na":
        if not criterion.allow_na:
            raise ScoreRuleError(f"{criterion.key}: N/A isn't allowed for this criterion")
        return None
    if result == "insufficient_evidence":
        return None
    if criterion.kind == "yes_no":
        if result == "partially_met":
            raise ScoreRuleError(f"{criterion.key}: a yes/no criterion can't be partly met")
        return top if result == "met" else Decimal(0)
    if result == "not_met":
        return Decimal(0)
    if result == "met":
        value = top if points is None else Decimal(points)
        if not Decimal(0) < value <= top:
            raise ScoreRuleError(f"{criterion.key}: met needs more than 0 and at most {top} points")
        return value.quantize(TWO)
    # partially_met
    if points is None or not Decimal(0) < Decimal(points) < top:
        raise ScoreRuleError(f"{criterion.key}: partly met needs between 0 and {top} points")
    return Decimal(points).quantize(TWO)


@dataclass(frozen=True, slots=True)
class Totals:
    points: Decimal
    max_points: Decimal
    percent: Decimal | None  # None when nothing was decided
    critical_failed: bool
    undecided: int  # criteria with insufficient evidence (needs review)


def totals(
    criteria: list[Criterion],
    results: dict[str, tuple[str, Decimal | None]],
    *,
    critical_fail_mode: str,
    cap_percent: int | None,
) -> Totals:
    points = max_points = Decimal(0)
    critical_failed = False
    undecided = 0
    for c in criteria:
        result, earned = results[c.key]
        if result == "insufficient_evidence":
            undecided += 1
        if result in UNDECIDED:
            continue
        max_points += c.max_points
        points += earned or 0
        if c.critical and result == "not_met":
            critical_failed = True
    if max_points == 0:
        return Totals(Decimal(0), Decimal(0), None, critical_failed, undecided)
    percent = points / max_points * 100
    if critical_failed:
        if critical_fail_mode == "zero":
            points, percent = Decimal(0), Decimal(0)
        elif cap_percent is not None and percent > cap_percent:
            percent = Decimal(cap_percent)
            points = max_points * percent / 100
    return Totals(
        points=points.quantize(TWO, ROUND_HALF_UP),
        max_points=max_points.quantize(TWO),
        percent=percent.quantize(TWO, ROUND_HALF_UP),
        critical_failed=critical_failed,
        undecided=undecided,
    )
