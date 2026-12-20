"""Phase 8: scorecard validation and the scoring rules (QA-02, QA-03). Code, not the model,
turns per-criterion results into points and totals."""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.schemas.qa import Criterion, TemplateInput
from app.services.qa.scoring import ScoreRuleError, criterion_points, totals

GREETING = Criterion(key="greeting", title="Greets the customer", kind="yes_no", max_points=5)
SOLVED = Criterion(key="solved", title="Resolves the issue", max_points=10)
DISCLOSURE = Criterion(
    key="disclosure",
    title="Reads the recording disclosure",
    kind="yes_no",
    max_points=5,
    critical=True,
    compliance=True,
)
UPSELL = Criterion(key="upsell", title="Offers an upgrade", max_points=5, allow_na=True)
ALL = [GREETING, SOLVED, DISCLOSURE, UPSELL]


def D(x: str) -> Decimal:  # noqa: N802
    return Decimal(x)


@pytest.mark.parametrize(
    ("criterion", "result", "points", "expected"),
    [
        (GREETING, "met", None, D("5")),
        (GREETING, "met", D("1"), D("5")),  # yes/no ignores points: met is all of them
        (GREETING, "not_met", None, D("0")),
        (SOLVED, "met", None, D("10.00")),
        (SOLVED, "met", D("8"), D("8.00")),
        (SOLVED, "partially_met", D("4.5"), D("4.50")),
        (SOLVED, "not_met", D("7"), D("0")),  # not met earns nothing, whatever is claimed
        (UPSELL, "na", None, None),
        (SOLVED, "insufficient_evidence", D("3"), None),
    ],
)
def test_criterion_points(
    criterion: Criterion, result: str, points: Decimal | None, expected: Decimal | None
) -> None:
    assert criterion_points(criterion, result, points) == expected


@pytest.mark.parametrize(
    ("criterion", "result", "points"),
    [
        (GREETING, "partially_met", D("2")),  # yes/no can't be partly met
        (SOLVED, "na", None),  # N/A not allowed here
        (SOLVED, "met", D("0")),
        (SOLVED, "met", D("11")),
        (SOLVED, "partially_met", D("10")),  # partly met is strictly between 0 and max
        (SOLVED, "partially_met", D("0")),
        (SOLVED, "partially_met", None),
    ],
)
def test_forbidden_combinations(criterion: Criterion, result: str, points: Decimal | None) -> None:
    with pytest.raises(ScoreRuleError):
        criterion_points(criterion, result, points)


def _results(**kv: tuple[str, str | None]) -> dict[str, tuple[str, Decimal | None]]:
    return {k: (r, None if p is None else D(p)) for k, (r, p) in kv.items()}


def test_totals_leave_undecided_criteria_out_of_the_maximum() -> None:
    t = totals(
        ALL,
        _results(
            greeting=("met", "5"),
            solved=("partially_met", "6"),
            disclosure=("met", "5"),
            upsell=("na", None),
        ),
        critical_fail_mode="zero",
        cap_percent=None,
    )
    assert (t.points, t.max_points, t.percent) == (D("16.00"), D("20.00"), D("80.00"))
    assert (t.critical_failed, t.undecided) == (False, 0)

    t = totals(
        ALL,
        _results(
            greeting=("met", "5"),
            solved=("insufficient_evidence", None),
            disclosure=("met", "5"),
            upsell=("not_met", "0"),
        ),
        critical_fail_mode="zero",
        cap_percent=None,
    )
    # 10 of 15: the undecided criterion neither helps nor hurts, but needs a reviewer.
    assert (t.points, t.max_points, t.percent, t.undecided) == (
        D("10.00"),
        D("15.00"),
        D("66.67"),
        1,
    )


def test_a_failed_critical_criterion_zeroes_or_caps_the_total() -> None:
    results = _results(
        greeting=("met", "5"),
        solved=("met", "10"),
        disclosure=("not_met", "0"),
        upsell=("met", "5"),
    )
    zero = totals(ALL, results, critical_fail_mode="zero", cap_percent=None)
    assert (zero.points, zero.max_points, zero.percent, zero.critical_failed) == (
        D("0.00"),
        D("25.00"),
        D("0.00"),
        True,
    )
    capped = totals(ALL, results, critical_fail_mode="cap", cap_percent=50)
    # 20/25 = 80%, capped at 50%: 12.5 points.
    assert (capped.points, capped.percent) == (D("12.50"), D("50.00"))
    low = _results(
        greeting=("not_met", "0"),
        solved=("not_met", "0"),
        disclosure=("not_met", "0"),
        upsell=("met", "5"),
    )
    # Already under the cap: the cap doesn't raise it.
    assert totals(ALL, low, critical_fail_mode="cap", cap_percent=50).percent == D("20.00")


def test_nothing_decided_has_no_percentage() -> None:
    t = totals([UPSELL], _results(upsell=("na", None)), critical_fail_mode="zero", cap_percent=None)
    assert (t.percent, t.max_points) == (None, D("0"))


def _template(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "name": "Support calls",
        "criteria": [c.model_dump() for c in ALL],
    }
    body.update(overrides)
    return body


def test_scorecard_validation() -> None:
    TemplateInput.model_validate(_template())
    capped = TemplateInput.model_validate(_template(critical_fail_mode="cap", cap_percent=40))
    assert capped.cap_percent == 40
    assert TemplateInput.model_validate(_template(cap_percent=40)).cap_percent is None

    bad = [
        _template(criteria=[]),
        _template(criteria=[GREETING.model_dump(), GREETING.model_dump()]),  # duplicate keys
        _template(critical_fail_mode="cap"),  # cap needs a percentage
        _template(criteria=[{**GREETING.model_dump(), "key": "Has Spaces"}]),
        _template(criteria=[{**GREETING.model_dump(), "max_points": 0}]),
        _template(criteria=[{**GREETING.model_dump(), "kind": "stars"}]),
        _template(name=" "),
        _template(unknown=True),
    ]
    for body in bad:
        with pytest.raises(ValidationError):
            TemplateInput.model_validate(body)
