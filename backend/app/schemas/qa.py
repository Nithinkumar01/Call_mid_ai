"""QA scorecards and evaluations (Module 8)."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

CriterionKind = Literal["scored", "yes_no"]
Result = Literal["met", "partially_met", "not_met", "na", "insufficient_evidence"]
CriticalMode = Literal["zero", "cap"]
_KEY = re.compile(r"^[a-z][a-z0-9_]{1,39}$")

Text200 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Text1000 = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Criterion(_Strict):
    """One line of a scorecard (QA-01, QA-02, QA-03, QA-07)."""

    key: str = Field(description="Stable ID, e.g. greeting")
    title: Text200
    description: Text1000 = ""
    guidance: Text1000 = ""  # what counts as met, for the AI and for reviewers
    kind: CriterionKind = "scored"
    max_points: int = Field(ge=1, le=100)
    allow_na: bool = False
    critical: bool = False  # failing it zeroes or caps the total
    compliance: bool = False  # shown as an "adherence indicator", never as "compliant"

    @field_validator("key")
    @classmethod
    def _key(cls, value: str) -> str:
        value = value.strip().lower()
        if not _KEY.match(value):
            raise ValueError(
                "Keys use 2-40 lowercase letters, digits or underscores, starting with a letter"
            )
        return value


class TemplateInput(_Strict):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=120)]
    description: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ""
    criteria: list[Criterion] = Field(min_length=1, max_length=50)
    critical_fail_mode: CriticalMode = "zero"
    cap_percent: int | None = Field(default=None, ge=0, le=100)

    @model_validator(mode="after")
    def _consistent(self) -> TemplateInput:
        keys = [c.key for c in self.criteria]
        if len(keys) != len(set(keys)):
            raise ValueError("Criterion keys must be unique")
        if self.critical_fail_mode == "cap" and self.cap_percent is None:
            raise ValueError("Set cap_percent when critical failures cap the score")
        if self.critical_fail_mode == "zero":
            self.cap_percent = None
        return self


class TemplateVersionSummary(BaseModel):
    id: uuid.UUID
    version: int
    created_at: datetime
    max_score: int


class TemplateResponse(BaseModel):
    id: uuid.UUID
    name: str
    description: str
    status: Literal["active", "archived"]
    is_default: bool
    current_version: int
    version_id: uuid.UUID
    criteria: list[Criterion]
    critical_fail_mode: CriticalMode
    cap_percent: int | None
    max_score: int
    created_at: datetime
    updated_at: datetime
    versions: list[TemplateVersionSummary] = Field(default_factory=list)
    evaluations: int = 0  # how many evaluations used any version of it


# --- evaluations -------------------------------------------------------------------------------


class ScoreResponse(BaseModel):
    criterion_key: str
    title: str
    kind: CriterionKind
    max_points: int
    allow_na: bool
    critical: bool
    compliance: bool
    ai_result: Result
    ai_points: Decimal | None
    ai_explanation: str
    evidence: list[dict[str, Any]]
    final_result: Result
    final_points: Decimal | None
    overridden: bool


class CorrectionResponse(BaseModel):
    action: Literal["override", "finalize", "reopen"]
    criterion_key: str | None
    before: dict[str, Any]
    after: dict[str, Any]
    reason: str
    actor: str | None
    created_at: datetime


class EvaluationResponse(BaseModel):
    id: uuid.UUID
    call_id: uuid.UUID
    template_id: uuid.UUID
    template_name: str
    template_version: int
    status: Literal["ai_pending", "ai_completed", "in_review", "finalized", "failed"]
    needs_review: bool
    ai_points: Decimal | None
    ai_max_points: Decimal | None
    ai_percent: Decimal | None
    ai_critical_failed: bool
    final_points: Decimal | None
    final_max_points: Decimal | None
    final_percent: Decimal | None
    final_critical_failed: bool
    critical_fail_mode: CriticalMode
    cap_percent: int | None
    reviewed_by: str | None
    finalized_at: datetime | None
    is_test_data: bool
    model: str
    prompt_version: str
    evidence_dropped: int
    created_at: datetime
    scores: list[ScoreResponse]
    history: list[CorrectionResponse]
    can_review: bool
    can_reopen: bool
    estimated_cost_usd: Decimal | None = None  # organization admins only


class EvaluationListItem(BaseModel):
    id: uuid.UUID
    call_id: uuid.UUID
    agent_name: str
    template_name: str
    status: str
    needs_review: bool
    final_percent: Decimal | None
    final_critical_failed: bool
    is_test_data: bool
    created_at: datetime


class EvaluationListParams(BaseModel):
    status: Literal["ai_completed", "in_review", "finalized"] | None = None
    needs_review: bool | None = None
    agent_id: uuid.UUID | None = None


class OverrideRequest(_Strict):
    result: Result
    points: Decimal | None = Field(default=None, ge=0)
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=1000)]


class FinalizeRequest(_Strict):
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] = ""


class ReopenRequest(_Strict):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=1000)]
