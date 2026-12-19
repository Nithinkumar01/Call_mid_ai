"""Authentication request/response schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    StringConstraints,
    model_validator,
)

from app.core.locale import check_timezone
from app.core.security import PASSWORD_MAX_LENGTH, password_policy_errors
from app.models.enums import Industry

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
# Upper bound checked before hashing; the full policy is applied in validators.
Password = Annotated[str, StringConstraints(min_length=1, max_length=PASSWORD_MAX_LENGTH)]


def _normalize_email(value: str) -> str:
    return value.strip().lower()


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RegisterOrganizationRequest(_StrictModel):
    organization_name: Name
    industry: Industry = Industry.OTHER
    country: Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}$")] = "IN"
    timezone: Annotated[str, StringConstraints(max_length=64), AfterValidator(check_timezone)] = (
        "Asia/Kolkata"
    )
    full_name: Name
    email: EmailStr
    password: Password
    accept_terms: Literal[True] = Field(description="The admin must accept the terms of service.")

    @model_validator(mode="after")
    def _check(self) -> RegisterOrganizationRequest:
        self.email = _normalize_email(self.email)
        errors = password_policy_errors(self.password, email=self.email)
        if errors:
            raise ValueError("password " + "; ".join(errors))
        return self


class LoginRequest(_StrictModel):
    email: EmailStr
    password: Password

    @model_validator(mode="after")
    def _normalize(self) -> LoginRequest:
        self.email = _normalize_email(self.email)
        return self


class ForgotPasswordRequest(_StrictModel):
    email: EmailStr

    @model_validator(mode="after")
    def _normalize(self) -> ForgotPasswordRequest:
        self.email = _normalize_email(self.email)
        return self


class ResetPasswordRequest(_StrictModel):
    token: Annotated[str, StringConstraints(min_length=20, max_length=200)]
    new_password: Password

    @model_validator(mode="after")
    def _check(self) -> ResetPasswordRequest:
        errors = password_policy_errors(self.new_password)
        if errors:
            raise ValueError("new_password " + "; ".join(errors))
        return self


class ChangePasswordRequest(_StrictModel):
    current_password: Password
    new_password: Password

    @model_validator(mode="after")
    def _check(self) -> ChangePasswordRequest:
        errors = password_policy_errors(self.new_password)
        if errors:
            raise ValueError("new_password " + "; ".join(errors))
        if self.new_password == self.current_password:
            raise ValueError("new_password must differ from the current password")
        return self


class TokenResponse(BaseModel):
    """The refresh token is never in the body: it is set as an httpOnly cookie."""

    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105 - OAuth2 token type, not a secret
    expires_in: int = Field(description="Access token lifetime in seconds")


class OrganizationSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    status: str
    industry: str
    timezone: str


class SubscriptionSummary(BaseModel):
    plan_code: str
    plan_name: str
    status: str
    trial_ends_at: datetime | None
    limits: dict[str, int | None]


class MeResponse(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    phone: str | None
    employee_code: str | None
    status: str
    is_platform_admin: bool
    roles: list[str]
    permissions: list[str]
    data_scope: Literal["platform", "organization", "team", "own"]
    organization: OrganizationSummary | None
    subscription: SubscriptionSummary | None
    last_login_at: datetime | None


class UpdateMeRequest(_StrictModel):
    full_name: Name | None = None
    phone: Annotated[str, StringConstraints(strip_whitespace=True, max_length=32)] | None = None


class SessionInfo(BaseModel):
    id: uuid.UUID
    created_at: datetime
    last_used_at: datetime | None
    expires_at: datetime
    ip_address: str | None
    user_agent: str | None
    current: bool
