"""Platform super-admin: organization oversight (ORG-04, ORG-06, PLT-01)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints


class PlatformOrganizationResponse(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    status: str
    industry: str
    country: str
    created_at: datetime
    suspended_at: datetime | None
    suspended_reason: str | None
    plan_code: str | None
    plan_name: str | None
    subscription_status: str | None
    trial_ends_at: datetime | None
    seats_used: int
    seat_limit: int | None
    last_activity_at: datetime | None


class PlatformOrganizationListParams(BaseModel):
    q: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None = None
    status: Literal["trial", "active", "past_due", "suspended", "cancelled"] | None = None


class SuspendOrganizationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]
