"""Enumerations stored as varchar + CHECK constraint."""

from __future__ import annotations

from enum import StrEnum


class OrganizationStatus(StrEnum):
    TRIAL = "trial"
    ACTIVE = "active"
    PAST_DUE = "past_due"
    SUSPENDED = "suspended"
    CANCELLED = "cancelled"


class TeamMemberRole(StrEnum):
    AGENT = "agent"
    SUPERVISOR = "supervisor"


class Industry(StrEnum):
    BPO = "bpo"
    CUSTOMER_SUPPORT = "customer_support"
    HEALTHCARE = "healthcare"
    EDUCATION = "education"
    BANKING_FINANCE = "banking_finance"
    REAL_ESTATE = "real_estate"
    OTHER = "other"


class SubscriptionStatus(StrEnum):
    TRIALING = "trialing"
    ACTIVE = "active"
    PAST_DUE = "past_due"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


class UserStatus(StrEnum):
    INVITED = "invited"
    ACTIVE = "active"
    DISABLED = "disabled"


def check_in(column: str, enum: type[StrEnum]) -> str:
    """SQL CHECK expression restricting ``column`` to the enum's values."""
    values = ", ".join(f"'{member.value}'" for member in enum)
    return f"{column} IN ({values})"
