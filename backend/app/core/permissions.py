"""Permission catalogue and system-role grants (MASTER_REQUIREMENTS §2.1).

This module is the source of truth used by application code. The seed migration
(``0003_seed_reference_data``) holds a frozen copy, and ``tests/db/test_seed_data.py`` fails if the
database and this catalogue drift apart — add a new migration when changing either.

Permissions say *what* a role may do. *Which records* it may see (own / team / organization)
is a separate data-scope rule enforced in services (Phase 3/4).
"""

from __future__ import annotations

from enum import StrEnum


class P(StrEnum):
    # Platform (super admin)
    PLATFORM_ORGS_MANAGE = "platform:organizations.manage"
    PLATFORM_PLANS_MANAGE = "platform:plans.manage"
    PLATFORM_USAGE_READ = "platform:usage.read"
    PLATFORM_CONFIG_MANAGE = "platform:config.manage"
    PLATFORM_JOBS_MANAGE = "platform:jobs.manage"
    # Organization
    ORG_READ = "organization:read"
    ORG_UPDATE = "organization:update"
    BRANCHES_READ = "branches:read"
    BRANCHES_MANAGE = "branches:manage"
    USERS_READ = "users:read"
    USERS_MANAGE = "users:manage"
    TEAMS_READ = "teams:read"
    TEAMS_MANAGE = "teams:manage"
    # Calls & AI results
    CALLS_READ = "calls:read"
    CALLS_UPLOAD = "calls:upload"
    CALLS_DELETE = "calls:delete"
    RECORDINGS_PLAY = "recordings:play"
    QA_TEMPLATES_READ = "qa_templates:read"
    QA_TEMPLATES_MANAGE = "qa_templates:manage"
    EVALUATIONS_READ = "evaluations:read"
    EVALUATIONS_REVIEW = "evaluations:review"
    # Insights
    ANALYTICS_READ = "analytics:read"
    REPORTS_EXPORT = "reports:export"
    # Administration
    SUBSCRIPTION_READ = "subscription:read"
    SUBSCRIPTION_MANAGE = "subscription:manage"
    INTEGRATIONS_MANAGE = "integrations:manage"
    AUDIT_LOGS_READ = "audit_logs:read"
    NOTIFICATIONS_READ = "notifications:read"


PERMISSION_DESCRIPTIONS: dict[P, str] = {
    P.PLATFORM_ORGS_MANAGE: "Create, suspend and activate organizations",
    P.PLATFORM_PLANS_MANAGE: "Manage the subscription plan catalogue",
    P.PLATFORM_USAGE_READ: "View platform-wide usage",
    P.PLATFORM_CONFIG_MANAGE: "Manage platform configuration",
    P.PLATFORM_JOBS_MANAGE: "Monitor and retry failed processing jobs",
    P.ORG_READ: "View organization profile",
    P.ORG_UPDATE: "Edit organization profile and settings",
    P.BRANCHES_READ: "View branches",
    P.BRANCHES_MANAGE: "Create, edit and remove branches",
    P.USERS_READ: "View employees",
    P.USERS_MANAGE: "Add, edit, deactivate employees and assign roles",
    P.TEAMS_READ: "View teams",
    P.TEAMS_MANAGE: "Create teams and assign members",
    P.CALLS_READ: "View calls, transcripts and AI insights",
    P.CALLS_UPLOAD: "Upload call recordings",
    P.CALLS_DELETE: "Delete calls and recordings",
    P.RECORDINGS_PLAY: "Play back call audio",
    P.QA_TEMPLATES_READ: "View QA evaluation templates",
    P.QA_TEMPLATES_MANAGE: "Create and edit QA evaluation templates",
    P.EVALUATIONS_READ: "View QA evaluations",
    P.EVALUATIONS_REVIEW: "Review, correct and finalize QA evaluations",
    P.ANALYTICS_READ: "View dashboards and analytics",
    P.REPORTS_EXPORT: "Generate and export reports",
    P.SUBSCRIPTION_READ: "View subscription and usage",
    P.SUBSCRIPTION_MANAGE: "Change subscription plan and billing details",
    P.INTEGRATIONS_MANAGE: "Manage telephony integrations and API keys",
    P.AUDIT_LOGS_READ: "View audit logs",
    P.NOTIFICATIONS_READ: "Receive in-app notifications",
}


class SystemRole(StrEnum):
    PLATFORM_ADMIN = "platform_admin"
    ORG_ADMIN = "org_admin"
    SUPERVISOR = "supervisor"
    AGENT = "agent"


_PLATFORM_ONLY = {p for p in P if p.value.startswith("platform:")}

SYSTEM_ROLE_PERMISSIONS: dict[SystemRole, frozenset[P]] = {
    SystemRole.PLATFORM_ADMIN: frozenset(
        _PLATFORM_ONLY
        | {
            P.ORG_READ,
            P.SUBSCRIPTION_READ,
            P.SUBSCRIPTION_MANAGE,
            P.AUDIT_LOGS_READ,
            P.ANALYTICS_READ,
        }
    ),
    SystemRole.ORG_ADMIN: frozenset(set(P) - _PLATFORM_ONLY),
    SystemRole.SUPERVISOR: frozenset(
        {
            P.ORG_READ,
            P.BRANCHES_READ,
            P.USERS_READ,
            P.TEAMS_READ,
            P.CALLS_READ,
            P.CALLS_UPLOAD,
            P.RECORDINGS_PLAY,
            P.QA_TEMPLATES_READ,
            P.EVALUATIONS_READ,
            P.EVALUATIONS_REVIEW,
            P.ANALYTICS_READ,
            P.REPORTS_EXPORT,
            P.NOTIFICATIONS_READ,
        }
    ),
    SystemRole.AGENT: frozenset(
        {
            P.ORG_READ,
            P.CALLS_READ,
            P.RECORDINGS_PLAY,
            P.EVALUATIONS_READ,
            P.ANALYTICS_READ,
            P.NOTIFICATIONS_READ,
        }
    ),
}
