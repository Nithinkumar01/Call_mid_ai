"""Reading and reviewing QA evaluations (QA-08, QA-09).

* **Visibility** follows the calls' data scope: admins see the organization, supervisors their
  teams. Agents see only **finalized** evaluations of their own calls; a draft the AI produced
  and nobody has checked is not shown to the person it judges.
* **Override**: a reviewer changes one criterion's result (and points) with a reason. The AI's
  original answer is kept beside it; the totals are recomputed by code; the change is written
  to the append-only correction history (the app's database role can't update or delete it).
* **Finalize**: only once no criterion is left "insufficient evidence". **Reopen** a finalized
  evaluation: organization admins only, with a reason.
* Nobody reviews an evaluation of their own call.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnprocessableError,
)
from app.core.permissions import P
from app.core.principal import DataScope, Principal
from app.models import (
    Call,
    Evaluation,
    EvaluationCorrection,
    EvaluationScore,
    QATemplate,
    QATemplateVersion,
    User,
)
from app.models.enums import CorrectionAction, EvaluationStatus
from app.repositories.base import Paginated
from app.schemas.common import PageParams
from app.schemas.qa import (
    CorrectionResponse,
    EvaluationListItem,
    EvaluationListParams,
    EvaluationResponse,
    FinalizeRequest,
    OverrideRequest,
    ReopenRequest,
    ScoreResponse,
)
from app.services.audit import AuditService, RequestMeta
from app.services.calls import scope_filter
from app.services.qa.scoring import ScoreRuleError, criterion_points, totals
from app.services.qa.templates import criteria_of

FINAL = EvaluationStatus.FINALIZED.value
REVIEWABLE = (EvaluationStatus.AI_COMPLETED.value, EvaluationStatus.IN_REVIEW.value)
UNDECIDED = "insufficient_evidence"


def _num(value: Decimal | None) -> str | None:
    return None if value is None else str(value)


class EvaluationService:
    def __init__(self, session: AsyncSession, meta: RequestMeta, principal: Principal) -> None:
        if principal.organization_id is None:
            raise PermissionDeniedError("This is only available inside an organization.")
        self.session = session
        self.principal = principal
        self.org_id: uuid.UUID = principal.organization_id
        self.audit = AuditService(session, meta)

    # --- helpers ------------------------------------------------------------------------
    def _require(self, permission: P) -> None:
        if not self.principal.has(permission):
            raise PermissionDeniedError()

    @property
    def _agent_only(self) -> bool:
        """Agents (own-data scope) see finalized evaluations only."""
        return self.principal.scope is DataScope.OWN

    def _scoped(self) -> Select[Evaluation, Call]:
        stmt = (
            select(Evaluation, Call)
            .join(Call, Call.id == Evaluation.call_id)
            .where(Evaluation.organization_id == self.org_id, Call.deleted_at.is_(None))
        )
        visible = scope_filter(self.principal)
        if visible is not None:
            stmt = stmt.where(visible)
        if self._agent_only:
            stmt = stmt.where(Evaluation.status == FINAL)
        return stmt

    async def _get(
        self, evaluation_id: uuid.UUID, *, for_update: bool = False
    ) -> tuple[Evaluation, Call]:
        stmt = self._scoped().where(Evaluation.id == evaluation_id)
        if for_update:
            stmt = stmt.with_for_update(of=Evaluation)
        row = (await self.session.execute(stmt)).first()
        if row is None:
            raise NotFoundError("Evaluation not found.")
        return row[0], row[1]

    async def _names(self, ids: set[uuid.UUID | None]) -> dict[uuid.UUID, str]:
        wanted = {i for i in ids if i is not None}
        if not wanted:
            return {}
        rows = await self.session.execute(
            select(User.id, User.full_name).where(User.id.in_(wanted))
        )
        return {r[0]: r[1] for r in rows}

    def _audit(self, action: str, evaluation: Evaluation, details: dict[str, object]) -> None:
        self.audit.record(
            action,
            organization_id=self.org_id,
            actor_user_id=self.principal.user_id,
            resource_type="evaluation",
            resource_id=evaluation.id,
            details={"call_id": str(evaluation.call_id), **details},
        )

    def _can_review(self, evaluation: Evaluation, call: Call) -> bool:
        return (
            self.principal.has(P.EVALUATIONS_REVIEW)
            and evaluation.status in REVIEWABLE
            and call.agent_id != self.principal.user_id
        )

    def _can_reopen(self, evaluation: Evaluation, call: Call) -> bool:
        return (
            self.principal.has(P.EVALUATIONS_REVIEW)
            and self.principal.scope is DataScope.ORGANIZATION
            and evaluation.status == FINAL
            and call.agent_id != self.principal.user_id
        )

    async def _response(self, evaluation: Evaluation, call: Call) -> EvaluationResponse:
        template = await self.session.get(QATemplate, evaluation.template_id)
        version = await self.session.get(QATemplateVersion, evaluation.template_version_id)
        assert template is not None
        assert version is not None
        criteria = {c.key: c for c in criteria_of(version)}
        scores = (
            await self.session.scalars(
                select(EvaluationScore).where(EvaluationScore.evaluation_id == evaluation.id)
            )
        ).all()
        order = list(criteria)
        scores = sorted(scores, key=lambda s: order.index(s.criterion_key))
        history = (
            await self.session.scalars(
                select(EvaluationCorrection)
                .where(EvaluationCorrection.evaluation_id == evaluation.id)
                .order_by(EvaluationCorrection.created_at, EvaluationCorrection.id)
            )
        ).all()
        names = await self._names({evaluation.reviewed_by_id} | {h.actor_id for h in history})
        admin = self.principal.scope is DataScope.ORGANIZATION
        cost = evaluation.cost_usd_micros
        return EvaluationResponse(
            id=evaluation.id,
            call_id=evaluation.call_id,
            template_id=template.id,
            template_name=version.name,
            template_version=version.version,
            status=evaluation.status,
            needs_review=evaluation.needs_review,
            ai_points=evaluation.ai_points,
            ai_max_points=evaluation.ai_max_points,
            ai_percent=evaluation.ai_percent,
            ai_critical_failed=evaluation.ai_critical_failed,
            final_points=evaluation.final_points,
            final_max_points=evaluation.final_max_points,
            final_percent=evaluation.final_percent,
            final_critical_failed=evaluation.final_critical_failed,
            critical_fail_mode=version.critical_fail_mode,
            cap_percent=version.cap_percent,
            reviewed_by=names.get(evaluation.reviewed_by_id) if evaluation.reviewed_by_id else None,
            finalized_at=evaluation.finalized_at,
            is_test_data=evaluation.is_test_data,
            model=evaluation.model,
            prompt_version=evaluation.prompt_version,
            evidence_dropped=evaluation.evidence_dropped,
            created_at=evaluation.created_at,
            scores=[
                ScoreResponse(
                    criterion_key=s.criterion_key,
                    title=criteria[s.criterion_key].title,
                    kind=criteria[s.criterion_key].kind,
                    max_points=criteria[s.criterion_key].max_points,
                    allow_na=criteria[s.criterion_key].allow_na,
                    critical=criteria[s.criterion_key].critical,
                    compliance=criteria[s.criterion_key].compliance,
                    ai_result=s.ai_result,
                    ai_points=s.ai_points,
                    ai_explanation=s.ai_explanation,
                    evidence=s.ai_evidence,
                    final_result=s.final_result,
                    final_points=s.final_points,
                    overridden=s.overridden,
                )
                for s in scores
                if s.criterion_key in criteria
            ],
            history=[
                CorrectionResponse(
                    action=h.action,
                    criterion_key=h.criterion_key,
                    before=h.before,
                    after=h.after,
                    reason=h.reason,
                    actor=names.get(h.actor_id) if h.actor_id else None,
                    created_at=h.created_at,
                )
                for h in history
            ],
            can_review=self._can_review(evaluation, call),
            can_reopen=self._can_reopen(evaluation, call),
            estimated_cost_usd=Decimal(cost) / 1_000_000 if admin and cost is not None else None,
        )

    # --- reading ------------------------------------------------------------------------
    async def for_call(self, call_id: uuid.UUID) -> EvaluationResponse:
        self._require(P.EVALUATIONS_READ)
        if not await self._call_visible(call_id):
            raise NotFoundError("Call not found.")
        row = (
            await self.session.execute(
                self._scoped()
                .where(Evaluation.call_id == call_id)
                .order_by(Evaluation.updated_at.desc())
                .limit(1)
            )
        ).first()
        if row is None:
            raise NotFoundError("This call hasn't been scored yet.", code="no_evaluation")
        return await self._response(row[0], row[1])

    async def _call_visible(self, call_id: uuid.UUID) -> bool:
        stmt = select(Call.id).where(
            Call.organization_id == self.org_id, Call.id == call_id, Call.deleted_at.is_(None)
        )
        visible = scope_filter(self.principal)
        if visible is not None:
            stmt = stmt.where(visible)
        return (await self.session.scalar(stmt)) is not None

    async def get(self, evaluation_id: uuid.UUID) -> EvaluationResponse:
        self._require(P.EVALUATIONS_READ)
        evaluation, call = await self._get(evaluation_id)
        return await self._response(evaluation, call)

    async def list(
        self, filters: EvaluationListParams, page: PageParams
    ) -> Paginated[EvaluationListItem]:
        """The review queue: what needs a person first, newest first."""
        self._require(P.EVALUATIONS_READ)
        agent = aliased(User)
        stmt = (
            self._scoped()
            .add_columns(agent.full_name, QATemplateVersion.name)
            .join(agent, agent.id == Call.agent_id)
            .join(QATemplateVersion, QATemplateVersion.id == Evaluation.template_version_id)
        )
        if filters.status:
            stmt = stmt.where(Evaluation.status == filters.status)
        if filters.needs_review is not None:
            stmt = stmt.where(Evaluation.needs_review.is_(filters.needs_review))
        if filters.agent_id:
            stmt = stmt.where(Call.agent_id == filters.agent_id)
        total = await self.session.scalar(select(func.count()).select_from(stmt.subquery()))
        rows = await self.session.execute(
            stmt.order_by(
                Evaluation.needs_review.desc(), Evaluation.created_at.desc(), Evaluation.id
            )
            .offset(page.offset)
            .limit(page.page_size)
        )
        items = [
            EvaluationListItem(
                id=e.id,
                call_id=e.call_id,
                agent_name=agent_name,
                template_name=template_name,
                status=e.status,
                needs_review=e.needs_review,
                final_percent=e.final_percent,
                final_critical_failed=e.final_critical_failed,
                is_test_data=e.is_test_data,
                created_at=e.created_at,
            )
            for e, _call, agent_name, template_name in rows
        ]
        return Paginated(
            items=items, total=int(total or 0), page=page.page, page_size=page.page_size
        )

    # --- reviewing ----------------------------------------------------------------------
    async def _for_review(self, evaluation_id: uuid.UUID) -> tuple[Evaluation, Call]:
        self._require(P.EVALUATIONS_REVIEW)
        evaluation, call = await self._get(evaluation_id, for_update=True)
        if call.agent_id == self.principal.user_id:
            raise PermissionDeniedError(
                "You can't review an evaluation of your own call.", code="own_call"
            )
        return evaluation, call

    def _record(
        self,
        evaluation: Evaluation,
        action: CorrectionAction,
        *,
        reason: str,
        criterion_key: str | None = None,
        before: dict[str, Any] | None = None,
        after: dict[str, Any] | None = None,
    ) -> None:
        self.session.add(
            EvaluationCorrection(
                organization_id=self.org_id,
                evaluation_id=evaluation.id,
                action=action.value,
                criterion_key=criterion_key,
                before=before or {},
                after=after or {},
                reason=reason,
                actor_id=self.principal.user_id,
            )
        )

    async def _recompute(self, evaluation: Evaluation) -> None:
        version = await self.session.get(QATemplateVersion, evaluation.template_version_id)
        assert version is not None
        scores = await self.session.scalars(
            select(EvaluationScore).where(EvaluationScore.evaluation_id == evaluation.id)
        )
        results = {s.criterion_key: (s.final_result, s.final_points) for s in scores}
        t = totals(
            criteria_of(version),
            results,
            critical_fail_mode=version.critical_fail_mode,
            cap_percent=version.cap_percent,
        )
        evaluation.final_points = t.points
        evaluation.final_max_points = t.max_points
        evaluation.final_percent = t.percent
        evaluation.final_critical_failed = t.critical_failed
        evaluation.needs_review = t.undecided > 0

    async def override(
        self, evaluation_id: uuid.UUID, criterion_key: str, body: OverrideRequest
    ) -> EvaluationResponse:
        evaluation, _call = await self._for_review(evaluation_id)
        if evaluation.status not in REVIEWABLE:
            raise ConflictError(
                "This evaluation is finalized. An admin can reopen it.", code="evaluation_final"
            )
        version = await self.session.get(QATemplateVersion, evaluation.template_version_id)
        assert version is not None
        criterion = next((c for c in criteria_of(version) if c.key == criterion_key), None)
        score = await self.session.scalar(
            select(EvaluationScore)
            .where(
                EvaluationScore.evaluation_id == evaluation.id,
                EvaluationScore.criterion_key == criterion_key,
            )
            .with_for_update()
        )
        if criterion is None or score is None:
            raise NotFoundError("This scorecard has no such criterion.")
        if body.result == UNDECIDED:
            raise UnprocessableError(
                "Choose a result: a reviewer decides instead of leaving it undecided.",
                code="invalid_result",
            )
        try:
            points = criterion_points(
                criterion, body.result, body.points if criterion.kind == "scored" else None
            )
        except ScoreRuleError as exc:
            raise UnprocessableError(str(exc), code="invalid_score") from exc
        before = {"result": score.final_result, "points": _num(score.final_points)}
        after = {"result": body.result, "points": _num(points)}
        if before == after:
            raise ConflictError("That's already the result.", code="no_change")
        score.final_result = body.result
        score.final_points = points
        score.overridden = (score.final_result, score.final_points) != (
            score.ai_result,
            score.ai_points,
        )
        await self.session.flush()
        old_percent = evaluation.final_percent
        await self._recompute(evaluation)
        evaluation.status = EvaluationStatus.IN_REVIEW.value
        evaluation.reviewed_by_id = self.principal.user_id
        self._record(
            evaluation,
            CorrectionAction.OVERRIDE,
            reason=body.reason,
            criterion_key=criterion_key,
            before=before,
            after=after,
        )
        self._audit(
            "evaluation.overridden",
            evaluation,
            {
                "criterion": criterion_key,
                "before": before,
                "after": after,
                "percent_before": _num(old_percent),
                "percent_after": _num(evaluation.final_percent),
            },
        )
        await self.session.commit()
        return await self.get(evaluation.id)

    async def finalize(self, evaluation_id: uuid.UUID, body: FinalizeRequest) -> EvaluationResponse:
        evaluation, _call = await self._for_review(evaluation_id)
        if evaluation.status not in REVIEWABLE:
            raise ConflictError("This evaluation is already finalized.", code="evaluation_final")
        undecided = await self.session.scalar(
            select(func.count())
            .select_from(EvaluationScore)
            .where(
                EvaluationScore.evaluation_id == evaluation.id,
                EvaluationScore.final_result == UNDECIDED,
            )
        )
        if undecided:
            raise ConflictError(
                f"Decide the {undecided} criteria marked 'insufficient evidence' first.",
                code="undecided_criteria",
            )
        await self._recompute(evaluation)
        evaluation.status = FINAL
        evaluation.finalized_at = datetime.now(UTC)
        evaluation.reviewed_by_id = self.principal.user_id
        evaluation.needs_review = False
        self._record(
            evaluation,
            CorrectionAction.FINALIZE,
            reason=body.note,
            after={"percent": _num(evaluation.final_percent)},
        )
        self._audit("evaluation.finalized", evaluation, {"percent": _num(evaluation.final_percent)})
        await self.session.commit()
        return await self.get(evaluation.id)

    async def reopen(self, evaluation_id: uuid.UUID, body: ReopenRequest) -> EvaluationResponse:
        evaluation, _call = await self._for_review(evaluation_id)
        if self.principal.scope is not DataScope.ORGANIZATION:
            raise PermissionDeniedError("Only an organization admin can reopen an evaluation.")
        if evaluation.status != FINAL:
            raise ConflictError("Only a finalized evaluation can be reopened.", code="not_final")
        evaluation.status = EvaluationStatus.IN_REVIEW.value
        evaluation.finalized_at = None
        await self._recompute(evaluation)
        self._record(evaluation, CorrectionAction.REOPEN, reason=body.reason)
        self._audit("evaluation.reopened", evaluation, {})
        await self.session.commit()
        return await self.get(evaluation.id)
