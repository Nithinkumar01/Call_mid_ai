"""seed reference data: permissions, system roles, role grants, plans

Data is frozen here on purpose (migrations must not change when application code changes).
``tests/db/test_seed_data.py`` verifies it matches ``app.core.permissions``.

Plan prices are intentionally NULL: pricing is a product decision still to be made, and billing
must never charge a plan without a confirmed price.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-19
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.utils.ids import uuid7

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PERMISSIONS: list[tuple[str, str, str]] = [
    ("platform:organizations.manage", "Create, suspend and activate organizations", "platform"),
    ("platform:plans.manage", "Manage the subscription plan catalogue", "platform"),
    ("platform:usage.read", "View platform-wide usage", "platform"),
    ("platform:config.manage", "Manage platform configuration", "platform"),
    ("platform:jobs.manage", "Monitor and retry failed processing jobs", "platform"),
    ("organization:read", "View organization profile", "organization"),
    ("organization:update", "Edit organization profile and settings", "organization"),
    ("branches:read", "View branches", "organization"),
    ("branches:manage", "Create, edit and remove branches", "organization"),
    ("users:read", "View employees", "organization"),
    ("users:manage", "Add, edit, deactivate employees and assign roles", "organization"),
    ("teams:read", "View teams", "organization"),
    ("teams:manage", "Create teams and assign members", "organization"),
    ("calls:read", "View calls, transcripts and AI insights", "calls"),
    ("calls:upload", "Upload call recordings", "calls"),
    ("calls:delete", "Delete calls and recordings", "calls"),
    ("recordings:play", "Play back call audio", "calls"),
    ("qa_templates:read", "View QA evaluation templates", "quality"),
    ("qa_templates:manage", "Create and edit QA evaluation templates", "quality"),
    ("evaluations:read", "View QA evaluations", "quality"),
    ("evaluations:review", "Review, correct and finalize QA evaluations", "quality"),
    ("analytics:read", "View dashboards and analytics", "insights"),
    ("reports:export", "Generate and export reports", "insights"),
    ("subscription:read", "View subscription and usage", "administration"),
    ("subscription:manage", "Change subscription plan and billing details", "administration"),
    ("integrations:manage", "Manage telephony integrations and API keys", "administration"),
    ("audit_logs:read", "View audit logs", "administration"),
    ("notifications:read", "Receive in-app notifications", "administration"),
]

_PLATFORM = [c for c, _, cat in PERMISSIONS if cat == "platform"]
_NON_PLATFORM = [c for c, _, cat in PERMISSIONS if cat != "platform"]

ROLES: list[tuple[str, str, str, list[str]]] = [
    (
        "platform_admin",
        "Platform Super Admin",
        "Operates the CallMind platform across organizations",
        [*_PLATFORM, "organization:read", "subscription:read", "subscription:manage",
         "audit_logs:read"],
    ),
    (
        "org_admin",
        "Organization Admin",
        "Full administration of one organization",
        _NON_PLATFORM,
    ),
    (
        "supervisor",
        "Supervisor",
        "Monitors assigned teams, reviews and corrects evaluations",
        ["organization:read", "branches:read", "users:read", "teams:read", "calls:read",
         "calls:upload", "recordings:play", "qa_templates:read", "evaluations:read",
         "evaluations:review", "analytics:read", "reports:export", "notifications:read"],
    ),
    (
        "agent",
        "Agent",
        "Sees own calls, feedback and performance",
        ["organization:read", "calls:read", "recordings:play", "evaluations:read",
         "analytics:read", "notifications:read"],
    ),
]

# limits: seats, monthly_minutes, storage_gb, max_retention_days, max_file_mb (None = unlimited
# / negotiated per contract). Prices NULL until confirmed by the product owner.
PLANS: list[dict[str, object]] = [
    {
        "code": "trial", "name": "Free Trial", "trial_days": 14, "sort_order": 0,
        "description": "14-day evaluation with limited usage.",
        "limits": {"seats": 5, "monthly_minutes": 300, "storage_gb": 5,
                   "max_retention_days": 30, "max_file_mb": 200},
        "features": {"pdf_reports": False, "api_access": False, "custom_qa_templates": True},
    },
    {
        "code": "starter", "name": "Starter", "trial_days": 0, "sort_order": 1,
        "description": "For small teams getting started with automated QA.",
        "limits": {"seats": 15, "monthly_minutes": 3000, "storage_gb": 50,
                   "max_retention_days": 90, "max_file_mb": 500},
        "features": {"pdf_reports": True, "api_access": False, "custom_qa_templates": True},
    },
    {
        "code": "growth", "name": "Growth", "trial_days": 0, "sort_order": 2,
        "description": "For growing contact centers with multiple teams.",
        "limits": {"seats": 75, "monthly_minutes": 15000, "storage_gb": 250,
                   "max_retention_days": 365, "max_file_mb": 500},
        "features": {"pdf_reports": True, "api_access": True, "custom_qa_templates": True},
    },
    {
        "code": "enterprise", "name": "Enterprise", "trial_days": 0, "sort_order": 3,
        "description": "Custom limits, integrations and contractual terms.",
        "limits": {"seats": None, "monthly_minutes": None, "storage_gb": None,
                   "max_retention_days": 3650, "max_file_mb": 1024},
        "features": {"pdf_reports": True, "api_access": True, "custom_qa_templates": True},
    },
]


def upgrade() -> None:
    conn = op.get_bind()

    permission_ids = {code: uuid7() for code, _, _ in PERMISSIONS}
    conn.execute(
        sa.text(
            "INSERT INTO permissions (id, code, description, category) "
            "VALUES (:id, :code, :description, :category)"
        ),
        [
            {"id": permission_ids[c], "code": c, "description": d, "category": cat}
            for c, d, cat in PERMISSIONS
        ],
    )

    for code, name, description, grants in ROLES:
        role_id = uuid7()
        conn.execute(
            sa.text(
                "INSERT INTO roles (id, organization_id, code, name, description, is_system) "
                "VALUES (:id, NULL, :code, :name, :description, true)"
            ),
            {"id": role_id, "code": code, "name": name, "description": description},
        )
        conn.execute(
            sa.text("INSERT INTO role_permissions (role_id, permission_id) VALUES (:r, :p)"),
            [{"r": role_id, "p": permission_ids[g]} for g in grants],
        )

    conn.execute(
        sa.text(
            "INSERT INTO plans (id, code, name, description, price_monthly_minor, currency, "
            "trial_days, limits, features, is_public, is_active, sort_order) "
            "VALUES (:id, :code, :name, :description, NULL, 'INR', :trial_days, "
            "CAST(:limits AS jsonb), CAST(:features AS jsonb), true, true, :sort_order)"
        ),
        [
            {
                "id": uuid7(),
                **{k: plan[k] for k in ("code", "name", "description", "trial_days", "sort_order")},
                "limits": json.dumps(plan["limits"]),
                "features": json.dumps(plan["features"]),
            }
            for plan in PLANS
        ],
    )


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        sa.text("DELETE FROM plans WHERE code = ANY(:codes)"),
        {"codes": [p["code"] for p in PLANS]},
    )
    conn.execute(
        sa.text("DELETE FROM roles WHERE organization_id IS NULL AND code = ANY(:codes)"),
        {"codes": [r[0] for r in ROLES]},
    )
    conn.execute(
        sa.text("DELETE FROM permissions WHERE code = ANY(:codes)"),
        {"codes": [p[0] for p in PERMISSIONS]},
    )
