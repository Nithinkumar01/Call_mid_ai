"""Phase 8: QA scorecards and evaluations at the database level.

Constraints are checked as the owner (so RLS can't help); isolation and the append-only
correction history as the runtime role.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.tenancy import TenantContext, tenant_session
from app.models import (
    Evaluation,
    EvaluationCorrection,
    EvaluationScore,
    QATemplate,
    QATemplateVersion,
    Transcript,
)
from tests.db.test_insight_constraints import _add, _call_with_transcript

Sessions = async_sessionmaker[AsyncSession]
CRITERIA = [{"key": "greeting", "title": "Greets", "kind": "yes_no", "max_points": 5}]


async def _template(
    sessions: Sessions, org_id: uuid.UUID, name: str = "Support", **extra: Any
) -> tuple[QATemplate, QATemplateVersion]:
    template = QATemplate(organization_id=org_id, name=name, **extra)
    await _add(sessions, template)
    version = QATemplateVersion(
        organization_id=org_id,
        template_id=template.id,
        version=1,
        name=name,
        criteria=CRITERIA,
        max_score=5,
    )
    await _add(sessions, version)
    return template, version


def _evaluation(org_id: uuid.UUID, call: Any, transcript: Any, t: Any, v: Any, **extra: Any) -> Any:
    return Evaluation(
        organization_id=org_id,
        call_id=call.id,
        template_id=t.id,
        template_version_id=v.id,
        transcript_id=transcript.id,
        provider="test",
        model="m",
        profile="p",
        prompt_version="qa-v1",
        **extra,
    )


@pytest.fixture
async def world(owner_sessions: Sessions, make_org: Any, make_user: Any) -> dict[str, Any]:
    a, b = await make_org("A"), await make_org("B")
    ua, ub = await make_user(a), await make_user(b)
    call_a, tr_a = await _call_with_transcript(owner_sessions, a.id, ua.id)
    call_b, tr_b = await _call_with_transcript(owner_sessions, b.id, ub.id)
    ta, va = await _template(owner_sessions, a.id)
    tb, vb = await _template(owner_sessions, b.id)
    return {
        "a": a,
        "b": b,
        "ua": ua,
        "call_a": call_a,
        "tr_a": tr_a,
        "call_b": call_b,
        "tr_b": tr_b,
        "ta": ta,
        "va": va,
        "tb": tb,
        "vb": vb,
    }


async def test_references_stay_in_their_organization(
    owner_sessions: Sessions, world: dict[str, Any]
) -> None:
    w = world
    cases = [
        ("fk_evaluations_template_same_org", {"t": w["tb"], "v": w["va"]}),
        ("fk_evaluations_version_same_org", {"t": w["ta"], "v": w["vb"]}),
        ("fk_evaluations_call_same_org", {"call": w["call_b"]}),
        ("fk_evaluations_transcript_same_org", {"transcript": w["tr_b"]}),
    ]
    for name, override in cases:
        args = {"call": w["call_a"], "transcript": w["tr_a"], "t": w["ta"], "v": w["va"]}
        args.update(override)
        with pytest.raises(IntegrityError, match=name):
            await _add(owner_sessions, _evaluation(w["a"].id, **args))
    with pytest.raises(IntegrityError, match="fk_qa_template_versions_template_same_org"):
        await _add(
            owner_sessions,
            QATemplateVersion(
                organization_id=w["a"].id,
                template_id=w["tb"].id,
                version=2,
                name="x",
                criteria=CRITERIA,
                max_score=5,
            ),
        )


async def test_scorecard_rules(owner_sessions: Sessions, world: dict[str, Any]) -> None:
    a = world["a"].id
    await _template(owner_sessions, a, "Sales", is_default=True)
    with pytest.raises(IntegrityError, match="uq_qa_templates_one_default"):
        await _template(owner_sessions, a, "Billing", is_default=True)
    with pytest.raises(IntegrityError, match="uq_qa_templates_org_name_active"):
        await _template(owner_sessions, a, "SALES")  # names are case-insensitive
    # An archived template frees its name, and can't be the default.
    await _template(owner_sessions, a, "Old", status="archived")
    await _template(owner_sessions, a, "old")
    with pytest.raises(IntegrityError, match="default_is_active"):
        await _template(owner_sessions, a, "Gone", status="archived", is_default=True)
    # Another organization may have a default of its own.
    await _template(owner_sessions, world["b"].id, "Sales", is_default=True)

    t = world["ta"]
    cases: list[tuple[dict[str, Any], str]] = [
        ({"version": 1}, "uq_qa_template_versions_version"),
        ({"version": 2, "critical_fail_mode": "cap"}, "cap_percent_set"),
        ({"version": 2, "cap_percent": 40}, "cap_percent_set"),
        ({"version": 2, "max_score": 0}, "max_score"),
    ]
    for bad, match in cases:
        fields: dict[str, Any] = {"name": "x", "criteria": CRITERIA, "max_score": 5}
        fields.update(bad)
        with pytest.raises(IntegrityError, match=match):
            await _add(
                owner_sessions, QATemplateVersion(organization_id=a, template_id=t.id, **fields)
            )


async def test_evaluation_rules(owner_sessions: Sessions, world: dict[str, Any]) -> None:
    w = world
    a = w["a"].id
    base = {"call": w["call_a"], "transcript": w["tr_a"], "t": w["ta"], "v": w["va"]}
    with pytest.raises(IntegrityError, match="finalized_consistent"):
        await _add(owner_sessions, _evaluation(a, **base, status="finalized"))
    with pytest.raises(IntegrityError, match="finalized_consistent"):
        await _add(owner_sessions, _evaluation(a, **base, finalized_at=datetime.now(UTC)))
    with pytest.raises(IntegrityError, match="final_percent_range"):
        await _add(owner_sessions, _evaluation(a, **base, final_percent=101))
    evaluation = _evaluation(a, **base)
    await _add(owner_sessions, evaluation)
    with pytest.raises(IntegrityError, match="uq_evaluations_call_template"):
        await _add(owner_sessions, _evaluation(a, **base))

    def score(**extra: Any) -> EvaluationScore:
        fields = {"criterion_key": "greeting", "ai_result": "met", "final_result": "met"}
        fields.update(extra)
        return EvaluationScore(organization_id=a, evaluation_id=evaluation.id, **fields)

    with pytest.raises(IntegrityError, match="ai_result"):
        await _add(owner_sessions, score(ai_result="compliant"))
    with pytest.raises(IntegrityError, match="final_points"):
        await _add(owner_sessions, score(final_points=-1))
    await _add(owner_sessions, score())
    with pytest.raises(IntegrityError, match="uq_evaluation_scores_criterion"):
        await _add(owner_sessions, score())
    with pytest.raises(IntegrityError, match="override_has_reason"):
        await _add(
            owner_sessions,
            EvaluationCorrection(
                organization_id=a, evaluation_id=evaluation.id, action="override", reason=""
            ),
        )


async def test_isolation_and_append_only_history(
    owner_sessions: Sessions, app_sessions: Sessions, world: dict[str, Any]
) -> None:
    w = world
    a, b = w["a"].id, w["b"].id
    ev_b = _evaluation(b, w["call_b"], w["tr_b"], w["tb"], w["vb"])
    await _add(owner_sessions, ev_b)

    async with tenant_session(app_sessions, TenantContext.for_tenant(a)) as s:
        for model in (QATemplate, QATemplateVersion, Evaluation):
            ids = set(await s.scalars(select(model.organization_id)))
            assert ids <= {a}, model.__tablename__
        assert await s.get(Evaluation, ev_b.id) is None
    async with tenant_session(app_sessions, TenantContext.for_tenant(a)) as s:
        s.add(QATemplate(organization_id=b, name="Forged"))
        with pytest.raises(ProgrammingError, match="row-level security"):
            await s.flush()

    ev_a = _evaluation(a, w["call_a"], w["tr_a"], w["ta"], w["va"])
    await _add(owner_sessions, ev_a)
    async with tenant_session(app_sessions, TenantContext.for_tenant(a)) as s, s.begin():
        s.add(
            EvaluationCorrection(
                organization_id=a,
                evaluation_id=ev_a.id,
                action="override",
                criterion_key="greeting",
                reason="The greeting is at 0:02",
                actor_id=w["ua"].id,
            )
        )
    for statement in (
        "UPDATE evaluation_corrections SET reason = 'rewritten'",
        "DELETE FROM evaluation_corrections",
        "TRUNCATE evaluation_corrections",
    ):
        async with tenant_session(app_sessions, TenantContext.for_tenant(a)) as s:
            with pytest.raises(DBAPIError, match="permission denied"):
                await s.execute(text(statement))
    async with tenant_session(app_sessions, TenantContext.for_tenant(b)) as s:
        assert await s.scalar(select(func.count()).select_from(EvaluationCorrection)) == 0

    # Transcript retention (run by the app role) removes the evaluation, its quotes and its
    # history with it: the evidence is transcript text, so it can't outlive the transcript.
    async with tenant_session(app_sessions, TenantContext.for_platform_admin()) as s, s.begin():
        await s.execute(delete(Transcript).where(Transcript.id == w["tr_a"].id))
    async with owner_sessions() as s:
        assert await s.get(Evaluation, ev_a.id) is None
        assert await s.scalar(select(func.count()).select_from(EvaluationCorrection)) == 0


async def test_runtime_role_privileges_on_history(
    owner_engine: AsyncEngine, settings: Settings
) -> None:
    role = settings.db_app_user
    async with owner_engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT has_table_privilege(:r, 'evaluation_corrections', 'INSERT'), "
                    "has_table_privilege(:r, 'evaluation_corrections', 'UPDATE'), "
                    "has_table_privilege(:r, 'evaluation_corrections', 'DELETE'), "
                    "has_table_privilege(:r, 'evaluation_scores', 'UPDATE')"
                ),
                {"r": role},
            )
        ).one()
    assert tuple(row) == (True, False, False, True)
