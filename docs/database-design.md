# Database Design

> Schema version: Alembic head `0003` · PostgreSQL 16 · Last updated 2026-12-19

This document covers the tables built so far (Phase 2) and the rules every future table must follow. Tables for later modules (teams, calls, transcripts, evaluations and so on) are planned in [ARCHITECTURE.md §6](../ARCHITECTURE.md). Each one is added in its own phase, with its own migration.

## 1. Conventions

| Rule | Detail |
|---|---|
| Primary keys | `uuid`, generated in the application as **UUIDv7** (`app/utils/ids.py`). Keys are time-ordered for index locality and still unguessable. |
| Timestamps | `created_at` and `updated_at` are `timestamptz` with default `now()`. The ORM refreshes `updated_at` on update. |
| Soft delete | `deleted_at timestamptz NULL` on organizations, branches and users. Repositories exclude deleted rows by default. Unique indexes are partial (`WHERE deleted_at IS NULL`), so an email or code can be reused once its old record is deleted. |
| Enumerations | `varchar` plus a `CHECK (col IN (...))` constraint; values come from `app/models/enums.py`. This makes migrations simpler than PostgreSQL enums. |
| Constraint names | Fixed naming convention (`pk_`, `fk_`, `uq_`, `ck_`, `ix_`), so migrations are deterministic |
| Tenant column | `organization_id uuid` references `organizations(id) ON DELETE RESTRICT`. Organizations are never hard-deleted while they own data. |
| Money | Integer minor units (`price_monthly_minor`, i.e. paise) plus an ISO currency code. Never floats. |
| Large objects | Audio is **never** stored in PostgreSQL. It goes in object storage, and the database keeps only its storage key and metadata (Phase 5). |

## 2. Tables (Phase 2)

### Tenant and subscription

| Table | Purpose | Key constraints |
|---|---|---|
| `organizations` | The tenant: profile, status, settings (JSONB), retention days | `uq(slug)`; checks on status, industry, slug format, ISO country, retention 1–3650 days |
| `plans` | **Global** plan catalogue: limits and features as JSONB; price is `NULL` until decided | `uq(code)`; price ≥ 0 or NULL |
| `subscriptions` | An organization's subscription to a plan, with gateway references (Phase 10) | Partial unique: **one live subscription** (`trialing`, `active` or `past_due`) per organization |
| `branches` | Locations within an organization | Partial unique `(organization_id, code)` among non-deleted branches |

### Identity and access

| Table | Purpose | Key constraints |
|---|---|---|
| `users` | Everyone who can sign in. Platform admins have `organization_id IS NULL`. | Email lowercase, and unique across all tenants among non-deleted users. `(organization_id, employee_code)` unique. A platform admin has no org, and every other user has exactly one. |
| `permissions` | **Global** catalogue of capabilities (`calls:read`, …) | `uq(code)` |
| `roles` | System roles (`organization_id NULL`, `is_system`) and future custom org roles | `uq(organization_id, code) NULLS NOT DISTINCT`; system roles must be global |
| `role_permissions` | **Global** role-to-permission mapping | Composite primary key |
| `user_roles` | Role assignments | Composite primary key `(user_id, role_id)` |
| `user_sessions` | Refresh-token sessions: SHA-256 hash only, rotation family, revocation | `uq(refresh_token_hash)`; partial index on active sessions |
| `password_reset_tokens` | Single-use reset and invite tokens (hash only) | `uq(token_hash)` |
| `audit_logs` | Append-only audit trail; the `metadata` column is JSONB | Index on `(organization_id, created_at DESC)`, plus resource and actor indexes |

### Seed data (migration `0003`)

- **28 permissions** and **4 system roles** with **51 grants**, as in requirements §2.1:
  - `platform_admin`: platform permissions, organization read, subscription, audit. It gets **no** routine access to call content.
  - `org_admin`: every non-platform permission.
  - `supervisor`: monitoring, review and export permissions.
  - `agent`: own calls, evaluations and analytics.
- **4 plans:** `trial` (14 days, 5 seats, 300 min/month), `starter`, `growth` and `enterprise`. All prices are **NULL**, since pricing is still a product decision.
- `tests/db/test_constraints_and_seed.py` fails if this seed data and `app/core/permissions.py` drift apart.

## 3. Tenant isolation (Row-Level Security)

### Roles

| Role | Attributes | Used by |
|---|---|---|
| `postgres` | superuser | Only the container's init script |
| `callmind_owner` | owns the schema; `BYPASSRLS` | Alembic migrations and admin tasks |
| `callmind_app` | `NOSUPERUSER NOBYPASSRLS`, owns nothing | The API and workers: **RLS always applies** |

Default privileges give `callmind_app` SELECT, INSERT, UPDATE and DELETE on tables the owner creates, and never TRUNCATE, because TRUNCATE ignores RLS. Migration `0002` then:
- revokes UPDATE and DELETE on `audit_logs`, making it append-only;
- revokes writes on the reference tables (`plans`, `permissions`, `role_permissions`);
- revokes everything on `alembic_version`.

### How the tenant reaches the database

```
request → authenticated user (Phase 3) → TenantContext(org_id, user_id, is_platform_admin)
        → bind_tenant(session, ctx)
        → after_begin listener, on EVERY transaction:
             SELECT set_config('app.current_org_id', '<uuid>', true),   -- transaction-local
                    set_config('app.is_platform_admin', 'on'|'off', true)
```

`is_local = true` means the values disappear at commit or rollback. A pooled connection therefore never carries one tenant's context into the next request. When no context is bound, both values are set to empty or off explicitly.

### Policies

```sql
app_current_org_id()    -- NULLIF(current_setting('app.current_org_id', true), '')::uuid
app_is_platform_admin() -- current_setting('app.is_platform_admin', true) = 'on'

-- standard tenant policy (subscriptions, branches, users, user_roles, user_sessions, password_reset_tokens)
USING      (organization_id = (SELECT app_current_org_id()) OR (SELECT app_is_platform_admin()))
WITH CHECK (same)
```

| Table | Policy |
|---|---|
| `organizations` | Same, on `id` |
| `roles` | System roles are readable by everyone. Writes are allowed only on the organization's own roles, so tenants can never change system roles. |
| `audit_logs` | SELECT and INSERT within the tenant only (no UPDATE or DELETE privilege at all) |

**The policies fail closed.** With no tenant set, `app_current_org_id()` is NULL, `organization_id = NULL` is never true, and the query sees **zero rows**. Wrapping the function in `(SELECT …)` lets PostgreSQL evaluate it once per query instead of once per row.

### Second layer: repositories

`TenantRepository` (`app/repositories/base.py`) requires an organization context and adds `WHERE organization_id = :org` to every query, independently of RLS. It refuses to insert a row for another organization. `tests/db/test_repositories.py` checks this filter **with RLS bypassed**, using the owner role, so the two layers are verified separately.

### Automatic guards for future tables

`tests/db/test_rls_coverage.py` fails the build if:
- any table with an `organization_id` column lacks `ENABLE` and `FORCE ROW LEVEL SECURITY` or a policy;
- a new model has no `organization_id` and isn't explicitly listed as global;
- the runtime role becomes a superuser, gains `BYPASSRLS` or owns a table;
- the runtime role's privileges change (append-only audit, read-only reference data, no TRUNCATE).

Negative control, run on 2026-12-19: with RLS disabled on `users`, 9 of the 15 isolation tests failed; re-enabling it made all of them pass again.

## 4. Migrations

| Revision | Content |
|---|---|
| `0001` | Core schema (12 tables, constraints, indexes) |
| `0002` | RLS helper functions, policies, privilege revocations |
| `0003` | Reference data (permissions, system roles, grants, plans) |

Rules:
- Migrations run as `callmind_owner` (`make migrate`, or the `bootstrap` compose service).
- Every migration must downgrade cleanly. `tests/db/test_00_migrations.py` runs `downgrade base` followed by `upgrade head`.
- `alembic check` runs in the test suite, so a model change without a migration fails CI.
- asyncpg runs one statement per call, so multi-statement SQL is split (see `_run` in `0002`).
- Data migrations keep frozen copies of their data and never import code that will change later.

## 5. Planned growth (not built yet)

- Partition `audit_logs`, `transcript_segments` and `usage_records` by month once they reach tens of millions of rows.
- Add a read replica for analytics.
- Add pre-aggregated daily statistics tables when dashboard queries miss their targets; measure first.
