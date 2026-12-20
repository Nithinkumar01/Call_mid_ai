# CallMind AI — Development Status

> **Last updated:** 2026-12-20
> **Current phase:** Phases 1–5 complete. Phases 6 (transcription) and 7 (AI analysis) are built and tested, and each is marked complete after a live run with a real model: that needs the product owner to choose the models and add their API keys. Phase 8 (QA evaluation) is built and tested the same way; its AI scoring also gets a live run once a real analysis model is configured. Phases 9 (dashboard, analytics, notifications), 10 (reports, usage, subscriptions) and 11 (testing, security, performance) are complete. Phase 12 (Docker deployment and production readiness) is complete; going live needs a server, a domain and a GitHub repository from the product owner. All 12 phases are delivered.
> **Related:** [MASTER_REQUIREMENTS.md](MASTER_REQUIREMENTS.md) · [ARCHITECTURE.md](ARCHITECTURE.md)

This file is the progress log. It is updated at the end of every phase and session, so that work can resume from here in any later session. Work proceeds **one phase at a time**, and each phase needs the product owner's approval before the next one starts.

Status legend: ⬜ not started · 🟨 in progress · ✅ done (tests executed and passing) · ⏸ deferred (with reason) · ⚠️ blocked

A phase is only marked ✅ when its automated tests have **actually been run** and the output is recorded below.

---

## 1. Roadmap (approved 2026-12-19)

| # | Phase | Status | Exit gate | Needs from product owner |
|---|---|---|---|---|
| 1 | Foundation and architecture | ✅ | Stack starts; `/health/ready` checks the real database, Redis and storage; API docs load; tests pass | — |
| 2 | Database design and multi-tenancy | ✅ | Migrations apply and roll back; tenant A cannot see tenant B even with raw SQL | — |
| 3 | Authentication, authorization, user management | ✅ | Auth, permission and cross-tenant tests over every route | — |
| 4 | Organization, branch, team, agent management | ✅ | Permission and tenant tests; screens work end to end | — |
| 5 | Call recording upload and storage (+ Celery foundation) | ✅ | Upload tests against real storage; spoofed files rejected; cross-tenant URLs refused | — |
| 6 | Transcription and speaker identification | 🟨 built; live provider run pending | Pipeline tests; one live provider run | STT provider and key; consented sample calls |
| 7 | Conversation analysis and summaries | 🟨 built; live model run pending | Tests with bad, partial and injected AI output; one live run | LLM provider and key |
| 8 | Configurable QA evaluation | 🟨 built; live run with a real model pending | Table-driven scoring tests; correction history | Real QA scorecard (optional) |
| 9 | Supervisor dashboard and analytics | ✅ | Aggregates checked against seeded data | — |
| 10 | Reports, billing and subscription management | ✅ | Report and plan-limit tests | Payment and email credentials (to switch them on) |
| 11 | Testing, security and performance | ✅ | E2E golden path; full authorization sweep; load report | — |
| 12 | Docker deployment and production readiness | ✅ | CI passes; restore drill tested; deployment guide | GitHub repo; cloud account |

Requirement IDs (e.g. `AUTH-04`) refer to [MASTER_REQUIREMENTS.md](MASTER_REQUIREMENTS.md).

---

## 2. Phase 1: Foundation and architecture ✅

### Implemented

- **Repository:** git repo (`main`), `.gitignore` (keeps `.env` and secrets out), `.env.example` documenting every variable, a local `.env` with random secrets (git-ignored, `chmod 600`).
- **Docker Compose** ([infrastructure/docker-compose.yml](infrastructure/docker-compose.yml)): Postgres 16, Redis 7 (AOF, `noeviction`), SeaweedFS (S3-compatible storage), Mailpit, a one-off `bootstrap` job (migrations and bucket setup), and the `api` service. All ports bind to 127.0.0.1, and every service has a health check and a memory limit sized for this 3.3 GB machine.
- **Database roles** ([init script](infrastructure/postgres/init/01-roles-and-databases.sh)):
  - `callmind_owner` owns the schema and runs migrations.
  - `callmind_app` is the runtime role: `NOSUPERUSER NOBYPASSRLS`, with DML only through default privileges.
  - Two databases: `callmind` and `callmind_test`.
- **FastAPI app factory** ([backend/app/main.py](backend/app/main.py)):
  - Settings validated at startup; production refuses placeholder secrets and `*` or `http://` CORS origins.
  - Lifespan-managed DB engine, Redis client and S3 client.
- **Logging and errors:**
  - Structured JSON logs carrying the request ID.
  - One error envelope `{error: {code, message, request_id, details}}`. Validation errors don't echo submitted input, and 500s never leak internal details.
- **Middleware:** request ID (incoming IDs validated, otherwise generated), access log, last-resort 500 handler, security headers (CSP, nosniff, DENY framing, no-store; HSTS in production), CORS allow-list.
- **Health endpoints:** `/health/live`, and `/health/ready`, which runs real checks against Postgres, Redis and storage with a per-check timeout and returns 503 with per-service status when any fails.
- **Storage adapter** (S3 API) and `python -m app.cli ensure-storage`, which is idempotent, creates a private bucket, and applies a public-access block where the server supports it.
- **Alembic** configured async, always running as the owner role.
- **Backend image:** multi-stage build on Python 3.12-slim, runs as non-root uid 10001, no server header, and doesn't trust forwarded headers from arbitrary IPs.
- **Frontend skeleton:**
  - React 19, TypeScript 6, Vite 8, Tailwind 4, TanStack Query and React Router 8.
  - An API client that maps the error envelope to `ApiError`.
  - A System Status page wired to the real `/health/ready`.
  - A Vite dev proxy for `/api` and `/health`.
- **Tooling:** Makefile (`make up / test / check / …`), ruff, mypy `--strict`, ESLint, Vitest, and the README.

### Decisions made in Phase 1

| Decision | Reason |
|---|---|
| **SeaweedFS** for local S3 storage instead of MinIO | The `minio/minio` image is no longer available on Docker Hub or Quay. SeaweedFS is Apache-2.0 and implements the S3 API. The code uses only the standard S3 API, so production runs on AWS S3 unchanged. |
| Bucket creation through `app.cli ensure-storage` (S3 API) | Vendor-neutral; the same command works on AWS |
| Host venv on Python 3.14; Docker image on Python 3.12 | The host already has 3.14; 3.12 gives the best compatibility for Celery and the audio and AI libraries in later phases. Both are exercised. |
| Exact version pins in `requirements.txt` | Reproducible builds. Versions in use: FastAPI 0.168, SQLAlchemy 2.1, Pydantic 2.14, Starlette 1.11. |

### Test results (executed 2026-12-19)

```
$ make check
ruff check:       All checks passed!
ruff format:      35 files already formatted
mypy --strict:    Success: no issues found in 29 source files
eslint / tsc:     clean
pytest:           27 passed in 1.37s
vitest:           Test Files 2 passed (2) · Tests 9 passed (9)
vite build:       ✓ built (351 kB JS / 110 kB gzip)
```

Live verification against the running Docker stack:

```
GET /health/live   → 200 {"status":"ok"}
GET /health/ready  → 200 {"status":"ok","checks":{"database":ok,"redis":ok,"storage":ok}}
GET /api/docs      → 200 text/html
api container user → uid=10001(callmind)
Vite proxy :5173/health/ready → 200 (same report)
Memory: api 104 MB, postgres 43 MB, storage 37 MB, mailpit 21 MB, redis 5 MB
```

Backend tests cover:
- Live and ready checks with real dependencies.
- A 503 when a dependency fails, using both a real engine pointed at a closed port and a failing check.
- Timeouts, with no leaking of internal error details.
- Request-ID generation, propagation and rejection of malformed IDs.
- 404 and 405 envelopes, generic 500s, and validation errors that don't echo input.
- Security headers, and CORS allow and deny.
- Config safety rules; production hides docs and turns on HSTS.

Frontend tests cover the API client's error mapping, and the status page's loading, healthy, degraded (503), error and refresh states.

### Known limitations after Phase 1
- The SeaweedFS image is `latest`. Pin a digest before CI (Phase 12). *Done in Phase 12: pinned to 4.58.*
- Nginx and the frontend container come in Phase 12. Development uses the Vite proxy. *Phase 12 used Caddy instead of Nginx.*

---

## 3. Phase 2: Database design and multi-tenancy ✅

### Implemented

- **Model foundation** ([backend/app/models/base.py](backend/app/models/base.py)):
  - UUIDv7 primary keys ([ids.py](backend/app/utils/ids.py); Python 3.12 has no `uuid7`).
  - DB-maintained timestamps, soft delete, and `TenantMixin` / `OptionalTenantMixin`.
  - Enums stored as varchar plus CHECK constraints; deterministic constraint names.
- **12 tables:**
  - `organizations`, `plans`, `subscriptions`, `branches`
  - `users`, `roles`, `permissions`, `role_permissions`, `user_roles`
  - `user_sessions`, `password_reset_tokens`, `audit_logs`
- **Constraints:**
  - Email lowercase and unique across tenants among non-deleted users; employee code unique per organization.
  - Platform admins have no organization; everyone else has exactly one.
  - One live subscription per organization; system roles are global.
  - Slug, country and retention checks.
- **Migrations:**
  - `0001` creates the schema. It was autogenerated, then reviewed, and 2 redundant indexes were removed.
  - `0002` adds RLS: helper functions, `ENABLE` + `FORCE` on 9 tables, fail-closed policies, append-only `audit_logs`, read-only reference tables, no runtime access to `alembic_version`.
  - `0003` seeds 28 permissions, 4 system roles, 51 grants and 4 plans.
- **Tenant runtime** ([backend/app/core/tenancy.py](backend/app/core/tenancy.py)):
  - A `TenantContext` is applied with `set_config(..., is_local => true)` by an `after_begin` listener on **every** transaction, so it survives commits and can't leak through the connection pool.
  - `bind_tenant()` and `tenant_session()` are ready for the API (Phase 3) and workers (Phase 5).
- **Repositories** ([backend/app/repositories/](backend/app/repositories/)):
  - `TenantRepository` needs an organization context, adds an organization filter to every query (independently of RLS), refuses inserts for other tenants, and excludes soft-deleted rows.
  - Also: `GlobalRepository`; concrete repositories for users (search escapes LIKE wildcards), branches, subscriptions, plans and the current organization; a `Paginated` result type.
- **Permission catalogue** ([backend/app/core/permissions.py](backend/app/core/permissions.py)) matching requirements §2.1. A test keeps it in sync with the seed data.
- **Documentation:** [docs/database-design.md](docs/database-design.md) (schema, roles, RLS design, migration rules).

### Decisions made in Phase 2

| Decision | Reason |
|---|---|
| Email is globally unique (not per organization) | It's the login identifier: one address maps to exactly one account, with no organization picker at login |
| The owner role has `BYPASSRLS`; the app role never does | Migrations and the narrow Phase 3 auth lookups (`SECURITY DEFINER` functions) must work across tenants; runtime code must not |
| Plan prices seeded as `NULL` | Pricing is a product decision, and billing must never charge an unpriced plan |
| Enums as varchar plus CHECK, not PG `ENUM` | Adding a value is a simple constraint change |
| Repositories return a plain `Paginated` dataclass | Converting ORM rows to API schemas belongs in the API layer, not the data layer |

### Test results (executed 2026-12-19)

```
$ make check
ruff check:       All checks passed!
ruff format:      56 files already formatted
mypy --strict:    Success: no issues found in 40 source files
eslint / tsc:     clean
pytest:           78 passed in 16.86s     (Phase 1: 27 → now 78)
coverage:         94% of backend app code (917 statements)
vitest:           9 passed
```

| Test file | What it proves |
|---|---|
| `tests/db/test_00_migrations.py` | `downgrade base` then `upgrade head` works; helper functions are dropped; `alembic check` finds no model/migration drift |
| `tests/db/test_rls_coverage.py` | **Every** table with `organization_id` has forced RLS and a policy; every model is tenant-scoped or explicitly global; the runtime role isn't superuser or BYPASSRLS and owns nothing; its privileges are exactly as designed |
| `tests/db/test_tenant_isolation.py` (15 tests, runtime role) | No context means zero rows; tenants see only their own rows via the ORM **and** raw SQL; direct ID lookups across tenants return nothing; cross-tenant INSERT is rejected by RLS; cross-tenant UPDATE and DELETE affect 0 rows; a row can't be moved to another tenant; the context survives commit; **a pooled connection doesn't leak the previous tenant**; platform admins see all tenants; platform-only rows are hidden from tenants; system roles are readable but immutable; audit logs are append-only and tenant-scoped; the runtime role can't disable RLS |
| `tests/db/test_repositories.py` | The repository filter works **even with RLS bypassed** (owner role); context is required; inserts into other tenants are refused; pagination and soft delete; LIKE wildcards are escaped |
| `tests/db/test_constraints_and_seed.py` | Unique, check and partial-index constraints; seeded permissions and grants match the application catalogue; the role matrix matches the requirements; plans are seeded without prices |
| `tests/test_storage.py` | Bucket creation is idempotent against real storage; a missing bucket and wrong credentials are both detected; the CLI works |
| `tests/unit/test_ids.py` | UUIDv7 version, variant, embedded timestamp, ordering and uniqueness |

**Negative control:** RLS on `users` was temporarily disabled in the test database. **9 of 15** isolation tests failed; after re-enabling it, **15 of 15** passed. The tests really detect a broken tenant boundary.

**Container check:** the dev database was rolled back to empty. Then `make up` rebuilt the image, and the `bootstrap` service (Python 3.12.16) applied `0001 → 0002 → 0003` cleanly; `/health/ready` returned all OK.

### Left for later phases (by design)
- `SECURITY DEFINER` functions for pre-authentication lookups (finding a user by email at login, or a session by refresh-token hash), plus pre-auth audit events. These belong with the code that uses them in **Phase 3**.
- The FastAPI dependency that builds `TenantContext` from the access token: **Phase 3**.
- Teams, agents, calls and the other domain tables are added in their own phases, each with a migration. The RLS coverage test will enforce protection on them automatically.

## 4. Phase 3: Authentication, authorization and user management ✅

### Implemented

**Backend**
- **Migration 0004:** four `SECURITY DEFINER` functions, the only code paths that cross tenants before sign-in.
  - `auth_find_user_by_email`, `auth_find_session` and `auth_find_password_token` look up by email or by token hash.
  - `audit_log_anonymous` accepts only `auth.*` actions.
  - Each has a pinned `search_path`. EXECUTE is revoked from PUBLIC and granted to the app role only.
- **Security core** ([backend/app/core/security.py](backend/app/core/security.py)):
  - Argon2id hashing, run in a thread. It rehashes when the parameters are raised, and a dummy verify for unknown accounts equalizes timing.
  - Password policy (requirement AUTH-05).
  - HS256 access JWTs (15 minutes) with pinned algorithm, issuer, audience and type. 256-bit opaque tokens stored as SHA-256.
- **Rate limiting** ([backend/app/core/rate_limit.py](backend/app/core/rate_limit.py)): Redis fixed window driven by an atomic Lua script. Identifiers are hashed, so Redis holds no PII.
- **Account lockout:** 5 failures lock an account for 15 minutes.
- **Auth service and routes:**
  - register (organization, trial subscription and first admin in one transaction), login, refresh, logout, logout-all, forgot and reset password.
  - Refresh tokens rotate, with **reuse detection**: a retired token revokes the whole family. The cookie is httpOnly, SameSite=Strict, scoped to `/api/v1/auth`, and refresh and logout need the CSRF header.
  - Generic `invalid_credentials` responses, and forgot-password always returns 202, so accounts can't be discovered.
- **Principal and RBAC** ([backend/app/api/deps.py](backend/app/api/deps.py), [backend/app/core/principal.py](backend/app/core/principal.py)):
  - Each request re-checks the session, user status, organization status and claim consistency against the database, so revocation takes effect on the next request.
  - `require(*permissions)` guards routes. Data scope (platform, organization, team or own) restricts what is visible.
- **Employee management** ([backend/app/services/users.py](backend/app/services/users.py)): invite by email, accept, list/search/filter, edit, roles, deactivate (revokes sessions at once), reactivate, resend invite. Guards:
  - plan seat limit;
  - branch must belong to the same organization;
  - no changing your own roles or deactivating yourself;
  - **last active admin**, serialized per organization with a transaction advisory lock (a race test proved it necessary).
- **Self-service** (`/me`): profile, change password (signs out other devices), list and revoke sessions.
- **Email:** SMTP sender (SSL, STARTTLS or auth) and HTML-escaped templates. Mail goes out after the transaction commits, and logs contain only the recipient's domain.
- **Audit:** login success and failure, lockout, register, password events, refresh reuse, and every user-management action, each with actor, IP, user agent and request id.
- **CLI:** `create-platform-admin` (there is no self-service sign-up for platform admins).

**Frontend**
- **Auth layer** ([frontend/src/auth/](frontend/src/auth/)):
  - Access token in memory only. The session is restored from the refresh cookie on reload.
  - Refresh is single-flight within a tab and serialized across tabs with the Web Locks API, which is needed because of reuse detection.
  - On a 401, the client refreshes and retries once, never in a loop.
  - Route guards. Post-login redirect protected against open redirects.
- **Pages:**
  - Sign in, Create organization, Forgot password, Reset password and Accept invitation (one page, two modes).
  - App layout whose sidebar lists only working screens, filtered by permission.
  - Home: organization, plan and scope.
  - My account: profile, password, sessions, sign out everywhere.
  - Employees: table, search, status filter, pagination, invite dialog with validation, role change, deactivate/reactivate, resend invite; read-only for supervisors.
  - 404 page.
- Server errors show the message, the validation details and the request id (for support).

**Docs:** [docs/api-documentation.md](docs/api-documentation.md); README updated (first sign-in, platform-admin CLI, SMTP settings).

### Decisions made in Phase 3

| Decision | Reason |
|---|---|
| Access token in memory; refresh token in an httpOnly cookie | XSS can't steal a long-lived credential; the cookie can't be read by script |
| Rotating refresh tokens with family revocation on reuse | A stolen refresh token stops working as soon as either party uses it |
| Principal re-validated against the DB on every request | Deactivation, logout and suspension apply at once, not after 15 minutes |
| 404 (not 403) for records outside your tenant or scope | No information about other organizations' data |
| Invitation = invited user + one-time token; accepting sets the password | One flow and one token table for invite and reset; nobody ever chooses a password for someone else |
| Seats count invited users | Inviting above the paid limit would otherwise be possible |
| Per-organization advisory lock for admin-removing operations | Without it, two admins demoting each other concurrently could leave an organization with no admin |
| Rate limiter fails open when Redis is down | Users can still sign in during a Redis outage; the DB lockout still protects accounts, and readiness reports Redis down |
| No new frontend form libraries | Five small forms; native state plus server validation keeps the dependency surface small |

### Test results (executed 2026-12-19)

```
$ make check
ruff check:       All checks passed!
ruff format:      86 files already formatted
mypy --strict:    Success: no issues found in 57 source files
eslint / tsc:     clean
pytest:           168 passed in 58.97s     (Phase 2: 78 → now 168)
coverage:         94% of backend app code (2277 statements)
vitest:           41 passed (5 files)
vite build:       OK (386 kB JS, 119 kB gzip)
```

| Test file | What it proves |
|---|---|
| `tests/api/test_auth.py` | Registration creates the organization, trial and admin, with secure cookie flags and audit rows; a duplicate email leaves no orphan organization; validation; wrong password and unknown email give identical responses; lockout and unlock; rate limit 429; inactive users and suspended organizations refused |
| `tests/api/test_tokens.py` | Missing, malformed, expired, forged and `alg=none` tokens refused; a tampered org claim is rejected; rotation, **reuse revokes the family**; CSRF; logout; logout-all; session revoke; change password; profile update |
| `tests/api/test_password_reset.py` | Real email through **Mailpit**; reset works and signs out every session; single use; a newer link invalidates the older; expired token; weak password; rate limit |
| `tests/api/test_users.py` | Invite → real email → accept → sign in as agent with scope `own`; trial seat limit; duplicates; search, filters and pagination; branch from another org refused; deactivation kills sessions; role rules; **two concurrent race tests** (mutual demotion, mutual deactivation) |
| `tests/api/test_rbac.py` | Agent: 403 on management, `/me` works. Supervisor: sees only self, can't manage. Org admin: full organization. Platform admin (via the CLI): platform scope, no tenant user management |
| `tests/api/test_api_isolation.py` | For **every** route with an ID (discovered from OpenAPI, so a new route can't be missed), another tenant's ID behaves exactly like a missing one and changes nothing; listing and search never cross tenants |
| `tests/db/test_rls_coverage.py` (new checks) | The only `SECURITY DEFINER` functions are the four reviewed ones; none executable by PUBLIC; `search_path` pinned; the anonymous audit function rejects non-auth actions |
| `tests/unit/test_security.py`, `test_rate_limit.py`, `test_email_sender.py` | Hashing, rehash, policy, tokens and JWT claim tampering; scope rules; rate limiter against real Redis (hashed keys, TTL, fails open); SMTP failure never breaks a request and never logs the full address |
| Frontend: `api.test.ts`, `session.test.ts`, `auth-flows.test.tsx`, `UsersPage.test.tsx` | Bearer only when asked; refresh-and-retry once, no loops; single-flight and Web Locks refresh; no sign-out on network errors; open-redirect guard; sign-in returns to the original page; session restore; agent can't see Employees; register, forgot, reset and invite flows; employee table, search, paging, invite validation, seat-limit error, deactivate, role change, resend; supervisor read-only |

**Negative control (race):** with the advisory lock disabled, the concurrency tests failed in 2 of 10 runs. With the lock, they passed 15 of 15. The first version of the lock was taken after row locks and **deadlocked**; the tests caught that, and it was fixed by taking the lock first.

**Live end-to-end** (Docker stack, real Postgres, Redis and Mailpit; container at migration `0004 (head)`), 16 of 16 steps as expected:

| Step | Result |
|---|---|
| Register | 201 and httpOnly cookie |
| `/me` | org_admin, organization scope, trial, 5 seats |
| Invite | Invitation email read from Mailpit, link correct |
| Accept invitation | 204 |
| Agent login | Scope `own` |
| Agent on `/users` | 403 |
| Wrong password | 401 |
| Refresh without CSRF header | 403 |
| Refresh | Rotated, 200 |
| Replayed old token | 401, and the newest token is revoked too (family) |
| Deactivate, then agent login | 401 |
| Logout | 204, then `/me` → 401 |

Through the Vite proxy: the SPA routes load, register returns 201 with cookie path `/api/v1/auth`, and the silent refresh returns 200.

### Known limitations after Phase 3 (by design, scheduled)
- Emails are sent by FastAPI background tasks after commit. They move to Celery with retries in **Phase 5**. If SMTP is down, the email is lost, the failure is logged, and the user can request another.
- The supervisor "team" scope shows only the supervisor until teams exist (**Phase 4**). The branch picker in the invite dialog also waits for Phase 4.
- Refresh sessions slide for 30 days with no absolute maximum yet. Expired and revoked session rows have no cleanup job yet (**Phase 5**, Celery beat).
- Email verification for self-registration (AUTH-11), MFA and SSO are deferred (P1/P2).
- If a browser lacks the Web Locks API, two tabs refreshing at the same instant can trigger reuse detection and sign the user out (safe failure). All current major browsers support Web Locks.
- The rate limiter fails open while Redis is down (see Decisions).

## 5. Phase 4: Organization, branch, team and agent management ✅

### Implemented

**Database (migration 0005)**
- New tables `teams` and `team_memberships`, both with RLS ENABLE + FORCE and the standard `tenant_isolation` policy.
- Membership role is `agent` or `supervisor`. A partial unique index allows an agent **one team at a time**; a supervisor may supervise several teams.
- **Same-organization foreign keys.** Every cross-table link (user → branch, team → branch, membership → team, membership → user) is a composite key on `(organization_id, id)`. The database itself refuses to link a record to another tenant's branch, team or user, even if application code had a bug.
- Team names are unique among active teams, case-insensitively.
- Users gain `languages` (at most 20) and `hire_date`.
- Data fix: existing organizations' retention clamped to their plan's maximum (the dev database's 2 organizations went from 90/365 to 30/30 days).
- Upgrade, downgrade and re-upgrade were tested; `alembic check` reports no drift.

**Backend**
- **Organization profile and settings** (`GET/PATCH /organization`):
  - name, industry, country, IANA timezone (validated against the system zone list), default language, retention;
  - settings are a validated JSON document, deep-merged on PATCH: allowed languages, whether agents may upload, notification preferences;
  - retention can't exceed the plan's limit (`retention_exceeds_plan`); the default language must be allowed;
  - new registrations now get retention capped to the plan (previously the trial got 90/365 days against a 30-day plan limit, which was a Phase 3 bug).
- **Branches:** CRUD with search, employee and team counts, unique code per organization, soft delete refused while employees or active teams use the branch.
- **Teams:** create, edit, archive (refused while agents remain; supervisor memberships end), restore, add and remove members.
  - Adding an agent who is in another team **moves** them, and the move is recorded in the audit log.
  - Role checks: only `agent` users can be agents; supervisors must hold `supervisor` or `org_admin`.
  - Role changes clean up memberships: removing `agent` takes the user out of their team, and removing every supervising role ends their supervisor memberships.
- **Supervisor data scope is now real.** It covers the agents of the active teams they supervise, plus themselves, loaded per request, so a team change applies on the next request. It covers both `/users` and `/teams`.
- **Agent profile** (requirement EMP-02): team, branch, employee code, languages, hire date; set when inviting and when editing. An agent's supervisor is derived from their team's supervisors rather than stored twice.
- **Platform organization management:** list with plan, subscription status, seats used, seat limit and last activity; suspend with a reason (revokes every session in the organization at once); reactivate (status restored from the live subscription).
- Every change is audit-logged with the fields changed.
- New reusable pieces: a `scoped_service` dependency, LIKE-pattern escaping for every search, and `app/core/locale.py` (supported languages and timezones).

**Frontend**
- **Organization settings:** profile, allowed languages, agent uploads, retention with the plan limit shown, notification preferences. The page says honestly that notification emails start when notifications are released.
- **Branches:** table with counts, add/edit dialog with validation, delete with the server's reason shown when it is refused; read-only for supervisors.
- **Teams:** list (active/archived), create, detail page with supervisors and agents, add member with a "will move from team X" warning, remove member, archive and restore; read-only for supervisors.
- **Employees:** team column and team filter; invite dialog gains team (agents only), branch, hire date and languages; new edit dialog.
- **Platform → Organizations:** table, search, status filter, suspend with a required reason, reactivate.
- The sidebar shows each screen only when the role has its permission; platform admins see Organizations and no tenant screens.

**Docs:** [docs/api-documentation.md](docs/api-documentation.md) has new Organization, Branches, Teams and Platform sections, and the new employee fields and errors.

### Decisions made in Phase 4

| Decision | Reason |
|---|---|
| Composite same-organization foreign keys | Tenant safety enforced by the database as well as by RLS and the service layer |
| Agent: one team at a time (partial unique index); supervisor: many teams | Matches how contact centers run; keeps "the agent's team" unambiguous for later dashboards |
| Adding an agent to a team moves them, with a UI warning | One action instead of remove-then-add; the audit log keeps the previous team |
| Supervisor scope loaded per request | A team change applies immediately, the same rule as session revocation in Phase 3 |
| Settings as validated JSONB, merged on PATCH | New settings need no migration; unknown keys are refused, so typos can't be stored |
| Branch delete is soft and refused while in use | Old calls and reports keep their branch; no orphaned employees |
| Archived teams remain editable | An admin can rename an archived team to free its name, then restore it |
| Platform admins get 403 on tenant screens | The platform role manages organizations; it doesn't act inside a tenant |

### Test results (executed 2026-12-19)

```
$ make lint typecheck test
ruff check:       All checks passed!
ruff format:      104 files already formatted
mypy --strict:    Success: no issues found in 70 source files
eslint / tsc:     clean
pytest:           211 passed in 92.78s     (Phase 3: 168 → now 211)
coverage:         95% of backend app code (3192 statements)
vitest:           59 passed (7 files)      (Phase 3: 41 → now 59)
vite build:       OK (417 kB JS, 124 kB gzip)
```

| Test file | What it proves |
|---|---|
| `tests/api/test_organization.py` (8) | Read and update; settings merge keeps untouched keys; retention above plan refused, with the limit in `details`; default language must be allowed; invalid timezone and language refused; new organizations get plan-capped retention; branch CRUD, search, duplicate code, delete in use refused; only admins edit the organization (agents can read it, PATCH → 403); branch permissions by role |
| `tests/api/test_teams.py` (10) | Create, rename, duplicate names (case-insensitive), archive refused while not empty, restore; add and move agents; role mismatch; idempotent re-add; remove; role changes clean up memberships; **supervisor sees only their team's agents and follows reassignment at once** |
| `tests/api/test_platform.py` (3) | List with seats and plan; suspend revokes sessions and blocks sign-in; reactivate restores trial status; error states; tenants get 403 |
| `tests/api/test_api_isolation.py` (23, rewritten) | Every ID route (users, sessions, branches, teams, team members, discovered from OpenAPI) behaves as "not found" for another tenant's IDs and **leaves tenant B's data unchanged**; another tenant's IDs in request bodies (branch, team, user) are refused; lists and search never cross tenants; all platform routes 403 for tenants |
| `tests/db/test_team_constraints.py` (5) | As the app role, at the SQL level: one team per agent; cross-tenant links refused by the composite keys; RLS hides other tenants' teams and memberships; active-name uniqueness |
| `tests/unit/test_scope_and_settings.py` (4) | `visible_team_ids` per scope; settings validation and merging |
| Frontend `organization.test.tsx` (9) | Sidebar by role (admin, platform admin, agent); settings save sends one merged PATCH; the default-language guard; server plan error shown; branch create with validation, delete-in-use message, supervisor read-only |
| Frontend `teams.test.tsx` (9) | Team list and detail; add agent with the move warning; archive error; remove member; supervisor read-only; create navigates to the new team; employee team column, edit dialog PATCH, team filter and team-only-for-agents in the invite dialog; platform suspend (reason required) and reactivate |

**Negative control:** supervisor scope was temporarily widened to the whole organization. 3 tests failed (`test_supervisor_scope_follows_team_assignment`, the RBAC supervisor test, unit `visible_team_ids`). After restoring the code, all passed.

**Container check:** `make up` rebuilt the image; the `bootstrap` service applied migration 0005, `alembic current` in the API container reports `0005 (head)`, and `/health/ready` reports database, Redis and storage OK.

**Live end-to-end** (Docker stack, real Postgres, Redis and Mailpit), **27 of 27 steps** as expected:

| Step | Result |
|---|---|
| Register organization | 201; retention 30/30 days (trial limit) |
| Retention 999 days | 422 `retention_exceeds_plan` |
| Change allowed languages | 200; notification settings kept (merge) |
| Create branch, teams Alpha and Beta | 201 |
| Invite agent into Alpha with branch, languages, hire date | 201, team set |
| Invite supervisor with a team | 422 `team_requires_agent` |
| Three invitations accepted through emails read from Mailpit | 204 |
| Add supervisor to Alpha; supervisor lists employees | Sees exactly Alpha's agent plus self |
| Supervisor opens Beta's agent / creates a team | 404 / 403 |
| Admin moves Beta's agent into Alpha | Alpha has 2 agents; the supervisor sees the moved agent **on the next request** |
| Agent opens `/teams` | 403 |
| Delete branch in use / archive non-empty team | 409 `branch_in_use` / 409 `team_not_empty` |
| Platform admin opens tenant `/teams` | 403 |
| Platform list | Seats 4 / 5, Free Trial |
| Tenant admin calls suspend | 403 |
| Platform admin suspends | Admin's open session → 401; sign-in → 403 `organization_suspended` |
| Reactivate | Status `trial`; sign-in works again |

Housekeeping after the live run:
- A test platform admin, `e2e-root@callmind.example.com`, was created in the **dev** database with the CLI for the suspend steps, then set to `disabled` (its sign-in now returns 401).
- The run's organizations (`E2E Phase4 …`) remain in the dev database, as with the Phase 3 run.
- The second run hit the password-reset rate limit (5 per IP per 15 minutes), which is correct behaviour; that one counter was deleted from the dev Redis to continue.

**Dev-box note:** this machine (3 CPUs, 3.4 GB RAM) was swapping about 700 MB during the phase. Database round trips rose from about 3 ms (Phase 1) to about 50 ms, and the isolation suite alone took 118 s. This comes from the environment, not the code; the timings will be measured again in Phase 11 on adequate hardware.

### Deferred (with reason)

| Item | Moves to | Reason |
|---|---|---|
| Organization logo (ORG-01) | Phase 5 | Needs the upload, validation and storage pipeline built in Phase 5 |
| Team performance view (TEAM-03) | Phase 9 | Needs evaluated calls |
| CSV import of employees (EMP-06, P1) | After the pilot | P1 priority |
| Notification emails per the stored preferences | Module 12 | Preferences are stored and editable now; nothing is sent yet, and the UI says so |
| `agents_can_upload` enforcement | Phase 5 | Uploads don't exist yet |
| Retention deletion job | Phase 5+ (Celery beat) | The limits are stored and capped now; the job that deletes data comes with the job runner |

## 6. Phase 5: Call recording upload and storage, plus the Celery foundation ✅

### Implemented

**Database (migration 0006)**
- New tables `calls`, `recordings` and `processing_jobs`, with RLS ENABLE + FORCE and the standard policy. They are protected by the RLS coverage test automatically.
- Every link is a composite same-organization foreign key: call → agent, uploader, consent confirmer, team and branch; recording → call; job → call.
- One *verified* copy of the same audio per organization: a partial unique index on the SHA-256 (REC-10).
- External ID is unique per organization; CHECKs cover status, direction, tags and the hash format.
- `organizations.logo_storage_key` and `logo_updated_at` (ORG-01).
- Upgrade, downgrade and re-upgrade tested; `alembic check` reports no drift.

**Upload pipeline** ([backend/app/services/calls.py](backend/app/services/calls.py), [backend/app/services/processing.py](backend/app/services/processing.py))
1. `POST /calls/uploads` checks everything that can be checked before any file is sent:
   - the agent is in the caller's scope and has the agent role;
   - the extension is accepted, and the browser's content type matches it;
   - the consent attestation (REC-08) uses the current statement version;
   - the language is enabled for the organization;
   - plan file size, storage and monthly minutes;
   - at most 20 unfinished uploads per user.
   It then returns signed upload URLs: one PUT, or one per part for files over 64 MB (multipart).
2. The browser sends the file **straight to storage** (REC-02). The API never handles audio.
3. `POST /calls/{id}/upload/complete` finishes the multipart upload and checks the stored size against the declared size and the file's magic bytes against its format (REC-03), then creates a processing job.
4. The Celery worker:
   - copies the file from the browser-writable **staging key** to a **final key** that no client can write to;
   - re-checks the size and signature on the copy;
   - runs **ffprobe** through a 15-minute internal signed URL;
   - hashes the file (streamed, constant memory);
   - checks duplicates and the plan's minutes;
   - marks the call `queued` (waiting for transcription in Phase 6) or `failed` with a code and a message the user can act on.
- **ffprobe hardening:**
  - no shell, with a timeout;
  - input protocols limited to HTTP(S), so it can't read local files;
  - demuxers limited to the accepted containers, so a crafted playlist can't make it fetch other URLs (verified live with an HLS file);
  - signed URLs are removed from error text;
  - when a file has no duration header (streamed FLAC, browser-recorded WebM), duration is measured from the packets.
- **Scope:** admins see the organization's calls; supervisors see their teams' agents' calls (and calls recorded for those teams); agents see their own. Anything else is 404.
- **Agent uploads:** when the organization enables `agents_can_upload`, agents get `calls:upload` for their own calls. This is computed per request.
- **Playback (REC-06):** `POST /calls/{id}/recording/playback` returns a signed URL valid for 5 minutes at most, after the scope check, with `inline` disposition and the stored content type. Every playback is audited (`recording.accessed`); the response is `no-store`.
- **Delete** removes the audio first (so a storage failure leaves the call unchanged), then soft-deletes the call and fails any open jobs. **Cancel** lets the uploader discard an unfinished upload.
- **Audit trail:** upload started, uploaded, validated or rejected, accessed, deleted, cancelled, logo changes, retention purges.

**Background jobs** ([backend/app/workers/](backend/app/workers/))
- **Infrastructure:**
  - Celery 5.7 on Redis DB 1, with `default`, `stt` and `llm` queues;
  - `acks_late` with `reject_on_worker_lost`, prefetch 1, and a visibility timeout longer than the longest task;
  - one worker container with beat embedded, to save memory.
- **Job rows are the source of truth:**
  - a worker claims a job with a row lock, so duplicate messages are ignored;
  - transient failures retry with exponential backoff and jitter, up to 5 attempts, then the call fails with `processing_failed`;
  - rejections are final immediately.
- **Email moved to Celery** (deferred from Phase 3), with retries. If the broker is unreachable, the API sends the email directly instead, so invitations and resets are never lost.
- **Beat schedule:**

  | Job | Interval | What it does |
  |---|---|---|
  | `dispatch_pending_jobs` | 5 min | Re-dispatches lost jobs; resets jobs whose worker died |
  | `expire_abandoned_uploads` | 15 min | Fails uploads never finished; removes staging objects once their links expire |
  | `apply_retention` | hourly | REC-07: deletes audio older than each organization's `retention_days_audio`; metadata kept, playback explains why |
  | `cleanup_sessions` | daily | Deletes sessions and one-time tokens expired more than 30 days ago (deferred from Phase 3) |

**Organization logo (ORG-01, deferred from Phase 4):**
- `PUT /organization/logo` takes the raw image, at most 1 MB. The server checks its signature before storing it: PNG, JPEG or WebP; SVG is refused because it can carry script.
- It is shown through 1-hour signed URLs, on the settings page and in the sidebar.

**Frontend**
- **Calls:**
  - list with search, status, direction and team filters, and pagination;
  - honest copy: "Transcription and AI analysis arrive in a later release";
  - auto-refresh while calls are being checked.
- **Upload dialog:**
  - agent picker, limited to the user's scope;
  - type and plan-size checks before sending;
  - direction, start time, customer reference (pseudonymous), language and tags;
  - the **consent statement shown verbatim and required**;
  - a progress bar; uploads directly to storage, multipart one part at a time; cancel.
  - A failed send cancels the upload on the server.
- **Call detail:**
  - status explanation, failure reason (with a link to the original for duplicates), recording facts measured by the server, consent attestation;
  - **Play recording** fetches a 5-minute link only when clicked; retention-deleted audio is explained;
  - delete for admins.
- **Logo** section in organization settings, and the logo in the sidebar.
- **Fixes found while testing:**
  - The shared `Modal` re-focused its first field whenever its `onClose` prop changed, which ate typed characters in dialogs that re-render. It now focuses once.
  - The API client forced a JSON content type on binary bodies.

**Docker:**
- the backend image includes Debian ffmpeg/ffprobe 7.1.6 (`packaging` pinned for kombu's Redis transport);
- a new `worker` service with a health check;
- the API signs browser URLs for `http://localhost:8333` (`S3_PUBLIC_ENDPOINT_URL`);
- `ensure-storage` configures bucket CORS for the app's origins only.

**Docs:** [docs/api-documentation.md](docs/api-documentation.md) has Calls and logo sections; the README covers the worker and ffmpeg.

### Decisions made in Phase 5

| Decision | Reason |
|---|---|
| Browser → storage with signed URLs; API never handles audio | REC-02; keeps the API small and fast on this machine |
| Staging key + server-side copy to a final key | Signed upload URLs can't be revoked. Without this, the uploader could overwrite validated audio (or exceed the plan's size) until the link expired. The live run proves a late PUT doesn't change the stored audio |
| Three content checks: extension/type claim, magic bytes at completion, ffprobe in the worker | Renamed executables never reach the worker, and ffprobe has the final say |
| Job rows, not Celery messages, are the source of truth | No lost or duplicated work across worker crashes, Redis restarts and duplicate deliveries |
| Async service code run with `asyncio.run` per task (pool-less engine) | Reuses the tenant-aware repositories and RLS path of the API instead of a second, sync data layer. ARCHITECTURE.md had planned sync sessions in workers |
| Email falls back to direct sending if the broker is down | Invitations and resets matter more than strict queueing |
| Retention clock starts at verification (upload time), not the call's start time | An old call uploaded today isn't deleted on arrival; the limit is about how long we hold the data |
| Plan minutes counted from verified audio this month, in the organization's timezone; purged audio still counts | It was processed; deleting it doesn't refund minutes |
| Customer reference must be pseudonymous (phone and email patterns refused) | REC-04; keeps contact details out of call metadata, lists and exports |
| Logo goes through the API (small), audio doesn't | The signature can be checked before anything is stored |
| Worker runs beat embedded, concurrency 1 | Memory on this 3.4 GB machine; production runs beat as its own service (Phase 12) |

### Test results (executed 2026-12-19)

```
$ make lint typecheck && pytest --cov && npm test && npm run build
ruff check / format:  All checks passed
mypy --strict:        Success: no issues found in 84 source files
eslint / tsc:         clean
pytest:               285 passed in 217.50s, then +5 DB constraint tests → 290 passed
                      (Phase 4: 211 → now 290)
coverage:             93% of backend app code (4769 statements)
vitest:               72 passed (8 files)   (Phase 4: 59 → now 72)
vite build:           OK (437 kB JS, 129 kB gzip)
```

**About ffprobe in this run:** ffmpeg isn't installed on the host yet (`sudo apt install -y ffmpeg` is pending). For this run, `ffprobe` and `ffmpeg` on the test PATH were two-line wrappers that execute the **same Debian ffmpeg 7.1.6 binaries from the backend image** (`docker run --rm -i --network host callmind-backend:dev ffprobe …`). So these are real ffprobe runs, not mocks. After the host install, `make test` uses the host binaries directly.

| Test file | What it proves |
|---|---|
| `tests/api/test_calls.py` (21) | Real uploads to real storage, then real ffprobe: WAV, MP3, OGG/Opus, FLAC, M4A and WebM accepted; multipart upload, including completion before all parts arrive (409); idempotent completion; renamed executable rejected at completion; WAV header + junk rejected by ffprobe, objects deleted and no signed URL in the stored error; Ogg named .mp3 rejected; size mismatch; duplicates detected and accepted again after deletion; request validation (format, type, consent, language, non-agent, size, phone/email customer reference, tags, future start, external ID); plan minutes (refused upfront when exhausted, rejected after probing when exceeded) and storage; supervisor/agent scope for list, detail and playback; agent self-upload only when allowed; only the uploader completes or cancels; delete removes audio and is audited; list filters and literal search; logo upload, signature checks, 413 and removal |
| `tests/api/test_processing_jobs.py` (9) | One job dispatched after commit; transient storage failures retry 4 times then give up and clean up; a late duplicate message is ignored; a job another worker is running is skipped; the sweep re-dispatches lost and stuck jobs, fails exhausted ones, and doesn't re-dispatch twice; abandoned uploads expired and leftover staging objects removed; retention deletes only audio past the limit, keeps metadata and audits; old sessions cleaned; **a real Celery worker** delivers an email from the real broker to Mailpit; email falls back to direct send when the broker is down |
| `tests/api/test_api_isolation.py` (28) | The five new `{call_id}` routes join the OpenAPI-driven sweep: another tenant's call is a 404 exactly like a missing one and stays unchanged; another tenant's agent in an upload body is `invalid_agent`; foreign filters match nothing |
| `tests/db/test_call_constraints.py` (5) | As the owner (RLS bypassed): cross-tenant agent, uploader, consent confirmer, recording and job links refused by composite keys; one verified copy per organization (rejected copies and other organizations allowed); CHECKs and the external ID rule; the runtime role can't read or write another organization's calls |
| `tests/unit/test_media_and_uploads.py` (36) | Signatures of every format; executables, PDF, zip, ELF, HTML, raw AAC and AVI refused; extension rules; image signatures exclude SVG; ffprobe parsing (cover art isn't video; NaN or negative durations); `Content-Disposition` can't be used for header injection; backoff bounds; server-built storage keys; upload request cleaning and validation; scope filter per role |
| `tests/test_config.py` (+3) | Inline dispatch refused in production; playback URLs capped at 5 minutes; storage CORS never includes `*` |
| Frontend `calls.test.tsx` (12), `organization.test.tsx` (+1) | List with honest status, scope text and server-side filters; agents without permission see no upload button; consent required, request body exact, file PUT to the signed storage URL with the signed type (never to the API), then completion; non-audio and oversized files refused locally; a failed send cancels on the server; plan error shown; agent self-upload; playback only on click; duplicate link; retention message; delete with confirmation; supervisors can't delete; logo PUT keeps the image's own type |

**Negative controls:**

| Change made temporarily | Tests that failed |
|---|---|
| Call scope filter removed | `test_supervisor_and_agent_scope`, `test_call_scope_by_role` |
| Signature check at completion skipped | `test_spoofed_file_is_rejected_and_deleted`, `test_content_must_match_extension` |

The file was restored from a backup each time, and checked for leftover changes.

**Container check:**
- `make up` rebuilt the image; `bootstrap` applied migration 0006 and set bucket CORS; `alembic current` in the API container reports `0006 (head)`; `/health/ready` is OK.
- The first start of the worker failed with `ModuleNotFoundError: packaging`. kombu's Redis transport imports it; the host venv happened to have it, the slim image didn't. It is now pinned in `requirements.txt`.
- Memory: worker 221 MB, API 131 MB, whole stack about 585 MB.

**Live end-to-end** (Docker: API, Celery worker with the image's ffprobe, real Postgres, Redis, SeaweedFS, Mailpit), **21 of 21 steps** passed:

| Step | Result |
|---|---|
| Invitation email | Delivered by the worker in 0.7 s |
| Upload options | 300 minutes, 200 MB maximum (trial) |
| Upload ticket | Signed for the browser endpoint `localhost:8333` |
| Storage CORS preflight | Allowed for the app's origin; refused for `https://evil.example` |
| Signed URL with a different `Content-Type` | 403 |
| Complete, then worker validation | `queued` in 1.4 s: wav/pcm_s16le, 4.000 s |
| Playback URL | Streams the exact original bytes |
| A late PUT to the old upload link | Accepted by storage (links can't be revoked) but **doesn't change** the stored audio |
| Agent plays own call | 200 |
| Renamed executable | `not_audio` at completion |
| WAV header + junk | `invalid_audio` from ffprobe, no signed URL in the error |
| Same audio uploaded again | `duplicate_recording` pointing to the original |
| Agent upload with the setting off | 403 |
| Search | Finds the call |
| Logo | Served back exactly; SVG refused |
| Delete | The playback URL then returns 404 from storage |

The worker's logs show the email task, one validation succeeded and two rejected; the API's logs show no inline job or email work.

### Deferred (with reason)

| Item | Moves to | Reason |
|---|---|---|
| Telephony ingestion API and HMAC webhooks (REC-09, P1) | After the pilot | P1 priority |
| Bulk upload with a CSV manifest (REC-11, P1) | After the pilot | P1 priority |
| Transcript retention | Phase 6 | Transcripts don't exist yet; the retention job reports `transcripts_purged: 0` |
| Statuses after `queued` (transcribing, analyzing, evaluating, completed) | Phases 6–8 | They need the STT and LLM stages |
| Usage records for billing (minutes, storage) | Phase 10 | Limits are enforced from live data now |
| Separate beat service, worker autoscaling | Phase 12 | Single embedded beat suits this machine |
| Concurrent uploads racing past the storage limit | Phase 11 | The check isn't serialized; the overshoot is bounded by the per-user limit of 20 unfinished uploads |

## 7. Phase 6: Transcription and speaker identification 🟨

**Status:** everything is built and tested except one exit-gate item: **a live run against a real speech-to-text provider**, which needs a model choice and an API key. Per the product owner (20 Dec 2026): "first develop the project; it should be dynamic; after that we'll decide which model to take". So the model is chosen in the browser, not in code.

### Implemented

**Model selection in the browser (requested during this phase)**
- Platform admin → **AI settings**:
  - add models (profiles) from presets, edit, remove, choose the active one;
  - "Test connection" sends a 2-second test tone through the profile;
  - each key's status (set or missing) is shown, never its value.
- **One adapter for any OpenAI-compatible `POST {base_url}/audio/transcriptions` API**, which covers OpenAI, the Hugging Face router and self-hosted Whisper servers. The profile says:
  - which response format the model returns (`diarized_json`, `verbose_json`, `json`);
  - whether it gives timestamps and separates speakers;
  - how to send the language hint, the upload limit, chunk length, timeout, and extra form fields.
- **Presets** use the facts from the providers' docs (checked 20 Dec 2026):

  | Preset | Price | What it returns | Notes |
  |---|---|---|---|
  | OpenAI `gpt-4o-transcribe-diarize` | $0.006/min | Speakers + timestamps | Deprecated, switch-off 26 Feb 2027 |
  | OpenAI `gpt-transcribe` | $0.0045/min | Text only | OpenAI's current recommended model |
  | OpenAI `whisper-1` | $0.006/min | Timestamps | Deprecated, switch-off 26 Feb 2027 |
  | Hugging Face router `whisper-large-v3` | Paid credits | Text | Free accounts get no credits |
  | Self-hosted Whisper server | Free | Depends on the server | Speed depends on its hardware |
  | Test provider | — | Fake, labelled data | Development only |

- **No secrets in the database or browser.**
  - A profile names the environment variable holding its key, and the name **must start with `AI_KEY_`**. Otherwise a profile could point at a server someone controls and name `DB_OWNER_PASSWORD` as its key; a negative control proved the tests catch that.
  - Outside development: https only, and no test provider.
  - Changes are audited (`platform.ai_settings_updated`).
- **`platform_settings` table:** global and readable by the runtime. RLS lets only the platform context write it, so a tenant session's UPDATE affects 0 rows and its INSERT is refused.

**Pipeline (migration 0007; STT-01 to STT-07)**
- **Follow-up jobs:** after validation succeeds, a transcription job is created in the same transaction and dispatched after commit.
- **Shared job code:** the job framework moved to `app/services/jobs.py`, so handlers don't import each other.
- **Audio preparation (ffmpeg, STT-01, STT-05):**
  - stereo calls are split into one mono stream per channel; others are mixed to mono;
  - audio is converted to 16 kHz, 32 kbps MP3 and cut into chunks under the model's upload limit;
  - ffmpeg's own segment list gives each chunk's exact start time.
  - Verified: 75 s of stereo became 3 chunks per channel at 0, 30.024 and 60.012 s.
- **Speaker roles (STT-06):**
  - stereo → by channel, using the new organization setting "Stereo recordings: agent's channel" (left or right). Reliable.
  - a model that separates speakers → the first speaker of each chunk is taken as the agent. An estimate, and the UI says so.
  - otherwise → `unknown`.
  - Each transcript stores which method was used (`speaker_source`).
- **Timestamps:**
  - segments are shifted back onto the call;
  - the encoder's padding is clamped to the recording's real duration (found by a test: a 12 s call's last segment ended at 12.069 s).
- **Transcript storage:** `transcripts` (provider, model, profile, `is_test_data`, language, confidence, speaker source, word count, billed audio seconds) and `transcript_segments`. Both are tenant tables with RLS and composite same-organization keys.
- **Failures never delete the recording:**

  | Problem | Effect |
  |---|---|
  | No model selected, or missing or rejected key | The call goes back to `queued` and is picked up automatically once fixed (a sweep every 10 minutes) |
  | Bad audio, or a request the provider refused | The call fails with the provider's reason; it can be reprocessed |
  | Timeouts, rate limits, outages | Retried with backoff, up to 5 attempts |

  Provider error messages never contain keys.
- **Reprocess** (STT-07): the "Transcribe now" / "Transcribe again" button (`POST /calls/{id}/transcription/retry`) replaces the transcript.
- **Transcript retention:** the hourly retention job deletes transcripts older than `retention_days_transcript` (deferred from Phase 5).
- Calls gain the status `transcribed` (waiting for AI analysis in Phase 7).

**Frontend**
- **AI settings page:** presets, the model form, test result, key status, and "None — transcription is off".
- **Call detail:**
  - a transcript with timestamps and agent/customer labels, plus a note on how the labels were decided;
  - clicking a line plays the audio from that moment (requesting the 5-minute link if needed);
  - test-provider output is always labelled "Test data";
  - Transcribe now / again;
  - honest status text for waiting, transcribing and transcribed.
- **Organization settings:** stereo agent channel.

**Dependencies:** `httpx` moved from dev to runtime requirements, for provider calls.

### Decisions made in Phase 6

| Decision | Reason |
|---|---|
| Model chosen at runtime in AI settings, not in code | The product owner asked for it to be dynamic and to choose the model later |
| One OpenAI-compatible adapter | OpenAI, the Hugging Face router and self-hosted Whisper servers all accept the same request, so switching provider is a settings change |
| Keys stay in `.env` as `AI_KEY_*`; profiles only name them | No secrets in the database or browser; no profile can make the server send other secrets |
| No local Whisper on this server | 3 CPUs and about 1.6 GB free memory: only the small model would fit, slow and weak on Telugu. A self-hosted server on better hardware plugs in through the same adapter |
| Stereo split by channel | Exact roles, with no reliance on the model's speaker separation |
| Missing key or model keeps calls waiting rather than failing | Fixing the settings is enough; nothing needs reprocessing by hand |
| A test provider exists, development only | The screens and pipeline can be shown and tested end to end without a key. Its output is stored and shown as test data, never as real |

### Test results (executed 20 Dec 2026)

```
$ make lint typecheck && pytest --cov && npm test && npm run build
ruff / format / mypy --strict (96 files) / eslint / tsc:  clean
pytest:   344 passed, 1 failed → fixed → 345 passed   (Phase 5: 290 → now 345)
          (the failure: a Phase 4 test expected the old default settings, without the new
           stereo_agent_channel; the expectation was updated)
coverage: 93% of backend app code (5550 statements)
vitest:   81 passed (9 files)                         (Phase 5: 72 → now 81)
build:    OK (454 kB JS, 134 kB gzip)
```

ffmpeg/ffprobe on the test PATH were again the wrappers that run the image's Debian ffmpeg 7.1.6; the host install is still pending. The wrappers now mount `/tmp`, so local files are visible.

| Test file | What it proves |
|---|---|
| `tests/unit/test_transcription.py` (37) | Profile rules: refuses non-`AI_KEY_*` key names such as `DB_OWNER_PASSWORD`, bad URLs, reserved extra fields, diarized output without speakers; test provider only in development; key lookup; parsing of `diarized_json`, `verbose_json` (language name → code, logprob → confidence), plain `json` and Hugging Face `chunks`; speaker roles by channel, per chunk and none; chunk sizing; **adapter HTTP contract** with a stub transport (URL, Bearer key, form fields, multipart file); 401/403/404 → configuration error, 429/5xx/timeouts/connection → retry, 400/413 → permanent; no key in any error; missing key → no request sent |
| `tests/api/test_transcription.py` (10) | Platform admin saves profiles (key status shown, value never), tenant admin 403, `DB_OWNER_PASSWORD` refused, audited; Test connection (works, missing key named, unreachable); upload → validation → transcription with real storage and ffmpeg; estimated roles; stereo roles follow the organization's channel setting; a 130 s call in 1-minute chunks keeps call times; calls wait until a model is selected, then the sweep queues them (once); missing key keeps the call waiting; unreachable provider retries then fails while keeping the audio; reprocess replaces the transcript with another model (agents 403); transcript retention |
| `tests/api/test_api_isolation.py` (+5) | The 2 new call routes in the cross-tenant sweep; tenants of either organization get 403 on all 3 AI settings routes |
| `tests/db/test_transcript_constraints.py` (3) | Transcripts and segments can't link across organizations; segment time and one-transcript-per-call constraints; the runtime role sees only its organization's transcripts; tenants read but can't write platform settings, while the platform context can |
| Frontend `ai.test.tsx` (5), `calls.test.tsx` (+4) | AI settings only for platform admins; preset → saved profile → selected; key status; test result shown; duplicate ID refused; transcript with speakers and how they were decided; clicking a line loads playback and plays; test data labelled; Transcribe now; "no model selected" error |

**Negative controls:**

| Change made temporarily | Tests that failed |
|---|---|
| `AI_KEY_` name check disabled | 3 `test_invalid_profiles` cases and `test_platform_admin_selects_the_model` |
| Agent channel forced to left | `test_stereo_calls_use_one_channel_per_speaker` |

Both files were restored from a backup each time and checked for leftover changes.

**Test isolation fix:** the cleanup fixture now runs before as well as after each test. It also clears `platform_settings` and `transcripts`. An interrupted session had left data that leaked into the next run.

**Container check:** `make up` rebuilt the image; `alembic current` reports `0007 (head)`; the worker has ffmpeg 7.1.6; health OK. Memory: worker 247 MB, API 134 MB.

**Live end-to-end** (Docker stack with the worker's own ffmpeg; the demo platform admin selecting models), **11 of 11 steps** passed:

| Step | Result |
|---|---|
| Tenant admin opens AI settings | 403 |
| Platform admin saves two profiles | Test provider, and OpenAI diarize reported as "key missing" (there is no `AI_KEY_OPENAI` on the server) |
| Test connection | Names the missing key for OpenAI; works for the test provider |
| Mono upload | Validated and transcribed by the worker in 2.1 s; labelled test data; 3 segments, agent/customer estimated, last segment ends at exactly 14,000 ms |
| Stereo upload | One channel per speaker (left = agent); 16.1 billed seconds for both channels |
| OpenAI selected without its key | The call waits, with error `transcription_config_error` naming the variable |
| Back to the test provider | Reprocess works; "Transcribe again" replaces the transcript |

The live run's calls were deleted afterwards. The test provider was left selected in the **development** stack so the screens can be seen, and its output is labelled as test data.

### Still to do before Phase 6 is ✅

| Item | Needs |
|---|---|
| Choose the real model in AI settings, put its key in `.env` as `AI_KEY_*`, restart the API and worker | Product owner's choice, for example OpenAI or a self-hosted Whisper server |
| Live run on real calls, plus accuracy (word error rate) on 10–20 consented sample calls in English, Hindi and Telugu | The sample calls |
| Host ffmpeg install (`sudo apt install -y ffmpeg`) | The product owner (sudo) |

### Known limitations (by design for now)
- Speaker labels from a model are per chunk; across chunks the agent is re-estimated each time. Stereo recordings avoid this.
- OpenAI's diarize and Whisper models are deprecated (switch-off 26 Feb 2027). Choosing another profile in AI settings is the migration path.
- PII redaction in transcripts (STT-08, P1) and custom vocabulary (STT-09, P2) aren't built.
- The live (real-time) transcription models aren't supported; only recorded calls.

## 8. Phase 7: Conversation analysis and summaries 🟨

**Status:** built and tested in 12 small tasks (7.1–7.12), each approved and verified before the next. Not marked ✅ until a live run with a real analysis model: per the product owner, the model and provider are chosen later in AI settings, so no provider or key is hard-coded, and a mock is used until then (development only).

### Implemented, by task

| Task | What |
|---|---|
| 7.1 | Inspection and plan (approved): mock in development only; one structured request per call; per-call agent insights only (aggregates in Phase 9, scoring in Phase 8) |
| 7.2 | Provider layer (`app/integrations/llm/`): one interface; one adapter for any OpenAI-compatible chat API (OpenAI, Hugging Face router, vLLM, Ollama) with `json_schema` / `json_object` / instructions-only output; error mapping (retry, permanent, configuration, unusable answer); a schema-driven deterministic mock; shared `AI_KEY_*` key reader |
| 7.3 | "Analysis model" section in AI settings: presets (model and prices left for the owner to enter), connection test showing tokens and cost, key status, **prices entered by the owner** (cost "unknown" without them) |
| 7.4 | Migration 0008: `ai_insights` (RLS, composite same-org keys, deleted with its transcript). Transcript preparation: numbered lines, **random per-request fence markers** against prompt injection, conservative token estimate. **Evidence verification**: the quote must be in the cited line, word for word apart from small typos |
| 7.5 | Analysis schema (strict JSON) and versioned prompt; customer sentiment (label, score, start, end, trend), with customer-only evidence and contradictions rejected; storing and replacing insights |
| 7.6 | Intent restricted to **each organization's own list** (new setting), topics, keywords; **tracked phrases found by code**, with counts by speaker |
| 7.7 | Short and detailed summaries and key points; **every number checked against the transcript** (any script, any separators), with unverified ones flagged |
| 7.8 | Resolution; action items (who and when); follow-up (forced when the agent or company owes an action); escalation (counted only with verified evidence); complaints and objections (removed without customer evidence) |
| 7.9 | Agent metrics **measured by code** (talk share, turns, monologue, silences, response time, interruptions, pace; or "unavailable" with the reason); agent tone, empathy, clarity, strengths and improvements, with agent-only evidence |
| 7.10 | `GET /calls/{id}/insights` (role scope; tokens and cost for organization admins only); insights panel (labelled AI-generated; test-data banner; unverified-number warnings; click any evidence to play the audio there); summary and sentiment in the calls list |
| 7.11 | Background `analyze_call` job on the `llm` queue after transcription (transcription moved to `stt`, a Phase 6 fix); **one repair attempt**; failures keep the call "Transcribed" with the reason; waiting sweep (never retries real failures); `POST /calls/{id}/analysis/retry` and "Analyse again" |
| 7.12 | Full check, security review, performance measurement, live run, documentation |

Prompt versions `2026-12-v1` to `v5`, one per section; every insight stores the version that produced it.

### Decisions made in Phase 7

| Decision | Reason |
|---|---|
| Model chosen at runtime; mock in development only | Product owner's instruction. Fake insights are never shown to customers: in production, calls simply wait |
| One structured request per call | Cheaper and consistent; one token count. Sections were still built and tested one at a time |
| Evidence matched word by word, with only small typos tolerated | A whole-text similarity score accepted a quote with "not" removed at 83% (threshold 85%), and "happy" for "unhappy". The word rule rejects both |
| Code decides what code can know | Tracked phrases, agent metrics, "follow-up required" and "escalation detected" are computed, not taken from the model |
| Unsupported items removed, not shown as "low confidence" | Dashboards (Phase 9) must only count complaints and escalations the transcript supports |
| Numbers flagged, not rejected | A number can be said in words and written in digits; a warning is honest without losing the summary |
| Insights deleted with their transcript | They quote it, so they must follow transcript retention |
| Cost and tokens for organization admins only | Commercial detail; agents and supervisors see the analysis itself |
| A failed analysis keeps the call "Transcribed" | The transcript is still valid; only the analysis needs another try |
| Prices entered by the owner, never hard-coded | Prices change; an unknown cost is recorded as unknown |

### Test results (executed 20 Dec 2026)

```
ruff / format / mypy --strict (113 files) / eslint / tsc:  clean
pytest:    519 passed (Phase 6: 345 → now 519), coverage 94% (6650 statements)
vitest:     90 passed (Phase 6: 81 → now 90)
build:     OK (476 kB JS, 139 kB gzip)
```

Analysis code coverage: analyzer 99%, agent metrics 98%, OpenAI-compatible adapter 96%, phrases 92%, mock 90%, job 86%.

**Negative controls** (one per task; each change was temporary and the file restored from a backup):

| Change made temporarily | Failing test(s) |
|---|---|
| Word-slip tolerance loosened | "happy/unhappy" test |
| Customer-only rule for sentiment removed | 2 tests |
| Intent-list check removed | Invented-intent test |
| Number flagging disabled | 5 tests |
| Escalation counted without evidence | 2 tests |
| Agent-only rule for feedback removed | 1 test |
| Sweep allowed to re-queue real failures | Sweep test |

**About the sweep control:** the first time, its test **passed** with the guard removed, because a separate 30-minute rule hid the problem. The test was corrected to age the failed job, and now fails without the guard.

**Bugs found by testing and fixed:**
- **Repeated phrases:** "cancel my account, cancel my account" counted once; counting now works by word position.
- **Lost tokens:** an invalid-JSON first answer's tokens weren't counted toward cost; they are now carried with the error.
- **Refusal text:** a model refusal's own text reached the call's failure message; it's now a fixed message (security review).
- **Test timeout:** a Phase 3 frontend test timed out once under heavy load; the async test timeout was raised from 1 to 3 seconds.

**Security review:**
- No raw model output is logged or stored; only validated, evidence-checked results are stored.
- Transcript text is fenced as untrusted input; tracked phrases and organization names are never sent to the model.
- RLS covers `ai_insights`; the job runs in the call's tenant context.
- Keys are `AI_KEY_*` only; https is required outside development.
- The frontend renders no raw HTML.

**Performance** (1-hour call, 720 lines, 50 pieces of evidence):
- Our processing takes 27 ms (English) to 41 ms (Telugu) median, so it's negligible next to the model.
- The request is about 25,000 tokens in English and about 50,000 in Telugu.
- A 32,000-token model can't take a 1-hour call: it fails with a clear `transcript_too_long`, never silently.
- **Recommendation:** choose an analysis model with a context window of at least 64,000 tokens (128,000 is comfortable).

**Live end-to-end** (Docker: API, Celery worker, real ffmpeg; demo accounts), **18 of 18 steps** passed:
- the platform admin manages analysis models and a tenant admin gets 403;
- upload → validate → transcribe → analyse in the worker took 2.6 s;
- the insight is labelled test data, all sections are present, and the 9 fake quotes were dropped;
- agent metrics were measured from the stereo call;
- tracked phrases come from the organization's settings;
- the agent reads their own call's insights without cost, another agent gets 404, and the agent can't trigger analysis;
- "Analyse again" replaces the insight;
- with no model selected the call waits, "Analyse now" explains why, and after selecting a model it is analysed.

The run's calls were deleted. The worker peaked at 283 MB of its 384 MB limit.

**Note on the demo data:** `sup@demo.callmind.example.com` was found **deactivated**. The audit log shows the demo admin did it in the app on 20 Dec at 00:39; it was left as set, and the live run skipped that account (supervisor scope is covered by the automated tests).

### Still to do before Phase 7 is ✅

| Item | Needs |
|---|---|
| Choose the analysis model (context window ≥ 64,000 tokens), enter its prices, add its key as `AI_KEY_*`, restart | Product owner |
| Live run on real calls; review the quality of summaries, sentiment and intent in English, Hindi and Telugu | Consented sample calls |

### Known limitations
- Very long calls need a large-context model; split-and-combine analysis of long calls is not built (only needed if a small model must be used).
- The waiting sweep retries configuration problems every 30 minutes at most.
- Speaker roles estimated by a model (non-stereo calls) limit the speaker rules: an "unknown" speaker counts as either party.
- Agent tone and behaviour are the model's assessment; QA scoring with human review comes in Phase 8.

## 9. Phase 8: Configurable QA evaluation 🟨

Approved 20 Dec 2026 ("start Phase 8 complete development"). Built and tested end to end. Not marked ✅ until the AI scoring is checked on real calls with a real analysis model (same dependency as Phase 7).

### Implemented

| Area | What |
|---|---|
| Data (migration 0009) | `qa_templates`, immutable `qa_template_versions` (criteria as a JSONB snapshot), `evaluations`, `evaluation_scores`, `evaluation_corrections`. RLS on all five; composite same-organization keys; one default and unique active names per organization (case-insensitive); CHECKs for results, ranges, cap mode and "finalized ⇔ finalized_at". **Correction history is append-only**: the app role has no UPDATE, DELETE or TRUNCATE on it |
| Scorecards (QA-01 to QA-04) | Criteria: yes/no or points (1–100), guidance, N/A allowed, critical, compliance. Critical failure zeroes or caps the score. Every save is a new version; evaluations keep the version they used. First scorecard becomes the default; make default, archive, restore. `/qa/templates` API and a **QA scorecards** page with an editor |
| Scoring rules (QA-02, QA-03) | Computed **by code** from per-criterion results: yes/no can't be partly met; N/A only where allowed; N/A and insufficient evidence are left out of the maximum |
| AI evaluator (QA-05 to QA-07) | Uses the platform's analysis model. The answer schema is built from the scorecard (only the results each criterion allows; points bounded). Fenced transcript; one repair attempt; tokens and cost counted. Quotes are verified against the transcript: a "met" or "partly met" without a verified quote becomes **insufficient evidence**; a critical "not met" without a quote needs review. Compliance criteria are worded as adherence indicators |
| Job and pipeline | `evaluate_call` on the `llm` queue after analysis: `analyzed` → `evaluating` → `completed`. Waits without a default scorecard or model; a sweep every 10 minutes picks waiting calls up. Failures keep the call `analyzed` with the reason. "Score now / Score again" (`POST /calls/{id}/evaluation/retry`); re-scoring replaces an AI-only evaluation |
| Review (QA-08, QA-09) | Override one criterion with a reason (AI answer kept beside it; totals recomputed); finalize (refused while any criterion is undecided); reopen (organization admins, with a reason); full history. Nobody reviews their own call. Once a person has worked on an evaluation, re-transcribing, re-analysing and re-scoring the call are refused |
| Visibility | Admins: organization; supervisors: their teams; **agents see only finalized evaluations of their own calls**. Cost only for organization admins |
| Frontend | QA evaluation panel on the call page (labelled AI-generated until finalized; test-data banner; click a quote to play there; correct, finalize, reopen; history). **QA reviews** queue (needs review first). **QA scorecards** page. Nav items by permission |

### Decisions made in Phase 8
- Criteria are stored as a snapshot in each immutable version, not in a separate criteria table (recorded in ARCHITECTURE.md as an as-built deviation).
- The development mock never produces supported judgements: its placeholder output has no real quotes, so it can't pass as an assessment.
- Agents don't see an unreviewed AI draft about themselves.
- Evaluations are deleted with their transcript under transcript retention, because their evidence is transcript text.
- Deferred (P1): QA-10 calibration metric, QA-11 sampling rules, QA-12 multiple scorecards per call (one default per organization for now).

### Test results (executed 20 Dec 2026)

```
ruff / format / mypy --strict (122 files) / eslint / tsc:  clean
pytest:    567 passed (Phase 7: 519 → now 567), coverage 94% (7680 statements)
vitest:    96 passed (Phase 7: 90 → now 96)
build:     OK (499 kB JS, 144 kB gzip)
```

QA code coverage: scoring 100%, evaluator 94%, review service 93%, scorecards 93%, job 81% (the uncovered lines are the stale-transcript and deleted-call race paths).

New tests: scoring rules and scorecard validation (20), AI evaluator (8), database constraints, RLS and append-only history (5), API end to end with the real pipeline and a local model server (4), the isolation sweep extended to the 12 new ID routes, and 6 frontend tests.

**Negative controls** (each change temporary; files restored and compared byte for byte):

| Change made temporarily | Failing test(s) |
|---|---|
| Unsupported "met" not downgraded | 2 evaluator tests |
| Critical-failure rule off | 2 tests |
| Undecided criteria counted in the maximum | 2 tests |
| Agents shown unreviewed drafts | API review test |
| Re-analysis allowed after a review | API review test |

**Live end-to-end** (Docker: API, Celery worker, real ffmpeg; demo accounts), **20 of 20 steps** passed:
- the admin creates a scorecard (it becomes the default); an agent gets 403;
- upload → validate → transcribe → analyse → score in the worker took 2.5 s;
- the mock evaluation is test data with no quotes and needs review; agents don't see the draft;
- finalize is refused while criteria are undecided; overrides recompute the score in code (critical failure applied) and are in the history; re-analysis is then refused;
- finalize, the agent then sees it (without cost), the admin reopens it;
- editing saves version 2; without a default the call waits and "Score now" explains why; after restoring, the new call uses version 2 while the first keeps version 1.

The run's calls were deleted and its scorecard archived. Worker 209 MB and API 138 MB of their 384 MB limits.

### Still to do before Phase 8 is ✅

| Item | Needs |
|---|---|
| Score real calls with the chosen analysis model and compare with a human reviewer's scores | Model and key (Phase 7), consented sample calls, a real scorecard (optional) |

### Known limitations
- One scorecard scores each call (the organization's default).
- The AI judges each criterion from the transcript only; tone-of-voice criteria can't be judged from text.
- The waiting sweep runs every 10 minutes.

## 10. Phase 9: Supervisor dashboard, analytics and notifications ✅

Approved 20 Dec 2026 ("yes approved, start Phase 9"). Marked ✅: none of it depends on a model choice. Charts of real AI results fill in once real models run (Phases 6–8); test-model output is kept out of the numbers by default.

### Implemented

| Area | What |
|---|---|
| Data (migration 0010) | `notifications` table (RLS; same-organization recipient key; one row per person and event, `uq_notifications_user_dedupe`; email outbox status), index `ix_calls_org_when` on the call's date, and `analytics:read` for platform admins |
| Analytics API (ANA-01 to ANA-09) | `GET /analytics/overview`, `/analytics/agents`, `/analytics/teams`. Filters: date range (organization time zone; daily or weekly), team, agent, branch, direction, language, organization (platform admins). Role scope reuses the calls scope (admin: organization, supervisor: their teams, agent: own calls and only finalized QA scores). Platform admins get totals only, no per-agent or per-team rows |
| Numbers | Calls (processed / in progress / failed, minutes, average length), QA average, critical failures and trend, sentiment distribution, average and trend, top call reasons, complaints and objections by call reason, escalation rate and trend, usage this month against the plan, agent leaderboard, team comparison |
| Test data | Results from the development mock and test models are left out by default and counted (`excluded_test_data`); an "Include test data" switch adds them |
| Notifications (NOT-01 to NOT-03) | In-app: call ready, call failed (uploader); escalation and low QA score below the organization's threshold (team supervisors and admins; never from test data); plan usage at 80% and 100% of minutes or storage, and trial ending within 3 days (admins). Raised by the job runner after each job and by Celery beat sweeps (usage hourly, trials every 6 hours). Deduplicated per person and event |
| Email | Outbox swept every minute; each type follows the organization's email switches (plan and trial warnings always go); 5 attempts, then marked failed |
| Frontend | Dashboard on the home page: KPI tiles, QA trend line, sentiment and escalation columns, ranked bars, usage meters, leaderboard with agent drill-down, team comparison, filters. Each chart has a hover tooltip and a table view. Notification bell (unread count, polled every 30 s), notifications page, and the low-score threshold and new email switches in Organization settings |

### Decisions made in Phase 9
- Platform admins see aggregates only; per-agent data stays inside the organization.
- Complaints and objections are grouped by the call's reason (their descriptions are free text).
- Alerts are never raised from test-model output, so the development mock can't page supervisors.
- Charts are plain SVG with the validated reference palette (no chart library added).
- The weekly summary email is kept as a preference but not built yet (P1).

### Test results (executed 20 Dec 2026)

```
ruff / format / mypy --strict (129 files) / eslint / tsc:  clean
pytest:    581 passed (Phase 8: 567 → now 581), coverage 94% (8275 statements)
vitest:    99 passed (Phase 8: 96 → now 99)
build:     OK
```

Coverage: notifications 89%, maintenance sweeps 96%.

New tests: analytics against seeded data in Asia/Kolkata (6: totals, QA, sentiment, intents, time-zone edges, filters, role scope, leaderboard, team comparison, platform view); notifications through the real pipeline with a local model server and the real Mailpit inbox (5: processed, failed, escalation, low score, test data silent, dedupe, read state, email switches, usage and trial sweeps); database constraints and RLS (2); the isolation sweep extended to the new ID route and to analytics filters; 3 frontend tests. Performance was not load-tested, at the product owner's request (small data sets only).

**Negative controls** (each change temporary; files restored and compared):

| Change made temporarily | Result |
|---|---|
| Role scope removed from analytics | Scope test fails |
| Test data no longer excluded | 2 analytics tests fail |
| Notification dedupe removed | Notification test fails |
| Alerts raised from test data | Test-data test fails |

**Live Docker run:** not run for this phase; the product owner asked for less testing at this stage. A live check script is ready (upload → in-app notification → email via the outbox → dashboard numbers) and runs with the Phase 11 golden-path test.

### Known limitations
- Per-agent breakdowns are computed on request; very large organizations may later need pre-computed daily rollups.
- No weekly summary email yet; no browser push notifications.
- The bell polls every 30 s (no live push).

---

## 11. Phase 10: Reports, usage and subscriptions ✅

Approved 20 Dec 2026 ("start Phase 10"). Built development-first with light tests, at the product owner's request. Online payments stay off until a gateway and prices are provided (BIL-05/06, P1).

### Implemented

| Area | What |
|---|---|
| Usage ledger (BIL-03, migration 0011) | `usage_records`: one append-only row per successful transcription (audio seconds), analysis or QA scoring (tokens, estimated cost), written by the job runner, deduplicated per job, kept after the call is deleted. RLS; the app role can't UPDATE, DELETE or TRUNCATE it. Backfilled from existing results. Test-model usage is recorded but flagged and left out of totals |
| Subscription (BIL-04) | `GET /subscription` and a **Subscription** page for admins: plan, status, trial end and billing period, this month's minutes, storage and seats against the plan, 6 months of processing and AI cost, the plan catalogue (prices show "Price on request" until set), and "billing by invoice" |
| Plan changes | Platform admins set an organization's plan and status (`PUT /platform/organizations/{id}/subscription`, "Plan" button on Organizations). The old subscription is kept; a plan the organization already outgrows (seats or storage) is refused |
| Trial expiry | The trial sweep marks ended trials `expired`; uploads and processing stop (plan limits already block them), sign-in and data stay, and the Subscription page says so |
| Limits (BIL-02) | Already enforced: monthly minutes when audio is accepted, storage at upload, seats on invite. Unchanged |
| Reports (RPT-01 to RPT-04, RPT-07) | **Reports** page (admins, supervisors): agent, team, call-list and quality-by-criterion reports for the chosen period, team and direction, as CSV downloads (spreadsheet-formula safe, audited). Quality report shown on the page too |
| Failure monitor (PLT-02) | **Processing jobs** page for platform admins: jobs across organizations with error class counts (no call content), filter by status and step, Retry (runs for the call's organization through the same rules, audited) |
| Team performance (TEAM-03) | Last 30 days on the team page: calls, talk time, average QA, escalation rate, and per-agent figures |

### Decisions made in Phase 10
- No payment gateway: billing is "manual invoicing" and the product never claims a payment happened. Plan changes are a platform-admin action with a reason.
- Retrying from the platform reuses the organization's own retry rules rather than a separate path.
- A single call's report is the call page (print to PDF from the browser); a server-made PDF (RPT-08) is P1.
- Expired trials keep sign-in so admins can see their data and the subscription page.

### Test results (executed 20 Dec 2026)

```
ruff / format / mypy --strict (135 files) / eslint / tsc:  clean
pytest:    588 passed (Phase 9: 581 → now 588); one stale expectation fixed after the run
vitest:    102 passed (Phase 9: 99 → now 102)
build:     OK
```

New tests (light): usage metering through the real pipeline and the subscription view (append-only ledger kept after deleting the call); reports CSV, test-data filter, quality report and role scope; plan change refused when too small, history kept, trial expiry, the failed-jobs monitor and platform retry; CSV formula protection; 3 frontend tests. The isolation sweep covers the two new platform ID routes and the jobs list. No live Docker run this phase (moved to Phase 11).

### Known limitations
- No online payments, invoices or GST invoices yet (BIL-05 to BIL-07).
- No PDF reports, scheduled report emails, sentiment or compliance reports (RPT-05, RPT-06, RPT-08, RPT-09).
- Tokens of failed AI attempts aren't metered (only results that were stored).
- Plan catalogue editing (prices and limits) is still done in the database (PLT-03).

---

## 12. Phase 11: Testing, security and performance ✅

Approved 20 Dec 2026 ("start Phase 11"). Kept light at the product owner's request: one end-to-end run on Docker, a 20-call load check, a route sweep, dependency scans, and the two known security gaps fixed. Details: [docs/security-review.md](docs/security-review.md).

### Done

| Item | Result |
|---|---|
| Rate limits on every endpoint | Every signed-in request: 600 a minute per user, 3,000 per organization (checked when the token is read, before database work). CSV exports 20 a minute, upload starts 60 a minute. 429 with `Retry-After` |
| Storage-limit race (known since Phase 5) | Upload starts are serialized per organization with a transaction lock; four simultaneous starts with room for one: exactly one accepted (the test fails without the lock) |
| Route security sweep | From the OpenAPI schema: only the 5 sign-in routes and health checks are public; every other route answers 401 without a token; no route returns 500 for any role (platform admin, admin, supervisor, agent) with unknown ids and junk bodies |
| Dependency scans (SEC-09) | `pip-audit` (pinned requirements and the installed environment) and `npm audit`: **no known vulnerabilities**. `make audit` added |
| Secrets | Repository scanned for key patterns: none; only `.env.example` is tracked |
| End-to-end on Docker | Golden path with the demo accounts and development mock models, **16 of 16 steps**: scorecard → upload → validate, transcribe, analyse, score in the worker (24.5 s, first call after a restart) → transcript and insights (labelled test data) → review, override, finalize → agent sees it → dashboard → call-list CSV and quality report → notification and its email via the outbox sweep → subscription usage from the ledger → platform failure monitor → agent refused exports |
| Load check (20 calls, as agreed) | 20 uploads started 10 at a time: uploads took 3.5 s; **all 20 processed end to end, none failed, in 56 s (2.8 s per call on average)** with the single worker. Memory: API 154 MB and worker 158 MB of 384 MB, Postgres 124 MB of 512 MB. Real models will be slower (network and model time); not measured until keys exist |

The run's 21 calls were deleted and its scorecard archived.

### Test results (executed 20 Dec 2026)

```
ruff / format / mypy --strict (135 files) / eslint / tsc:  clean
pytest:    596 passed (Phase 10: 588 → now 596), coverage 94% (8808 statements)
vitest:    102 passed (no frontend changes in this phase)
pip-audit / npm audit:  no known vulnerabilities
Docker golden path:     16 of 16 steps; 20-call load check: 20 of 20 completed
```

New tests: per-user API rate limit (429 with Retry-After, other users unaffected); simultaneous uploads against the storage limit (with a negative control: it fails without the lock); the route sweep (public list exact, 401 everywhere else, no 500 for four roles with junk input).

### Not done (by agreement or blocked)
- A browser-driven end-to-end test (the golden path ran through the API; the screens are covered by component tests).
- A large load test (only 20 calls, at the product owner's request).
- TLS, encryption at rest and CI scans come with Phase 12.

---

## 13. Phase 12: Docker deployment and production readiness ✅

Approved 20 Dec 2026 ("start Phase 12"). Testing kept light, as agreed. Guide:
[docs/deployment-guide.md](docs/deployment-guide.md). Product guide:
[docs/user-guide.md](docs/user-guide.md).

### Done

| Item | Result |
|---|---|
| Production stack | `infrastructure/docker-compose.prod.yml`. Only Caddy publishes ports (80/443). It runs a separate `beat` service, uvicorn workers set through `API_WORKERS`, memory limits (about 3.5 GB in total), health checks, rotated JSON logs, Redis append-only file. Bundled SeaweedFS is optional (`--scale storage=0` for external S3). No test database in production (`CREATE_TEST_DB=0`) |
| HTTPS and web image | `frontend/Dockerfile`: Node build, then `caddy:2-alpine` (92 MB). Automatic Let's Encrypt, HSTS, CSP, immutable cache for hashed assets, SPA fallback, `/api` and `/health` proxied. Optional storage site with a 2 GB upload limit. Caddy replaces Nginx (noted in ARCHITECTURE.md) |
| Settings | `.env.production.example` (names and placeholders only). The filled-in template passes the production checks in `config.py`, and the placeholder `SECRET_KEY` is refused |
| CI | `.github/workflows/ci.yml` has four jobs: backend (ruff, mypy, pytest on real Postgres, Redis, SeaweedFS and Mailpit), frontend (eslint, tsc, vitest, build), audit (pip-audit, npm audit) and images (compose and Caddy validation, both image builds) |
| Backup and restore | `scripts/backup.sh`: `pg_dump -Fc`, exact row counts, an incremental recordings mirror with a SHA-256 manifest per backup, checksums, 14-day retention. `scripts/restore.sh --drill` / `--replace`. New CLI commands: `storage-export`, `storage-import`, `storage-count`, `storage-drop-bucket` |
| Restore drill (dev stack) | **Passed.** All 29 tables have matching row counts, schema version 0011, RLS forced on 25 tables, and the app role sees 0 calls with no tenant context. 5 of 5 recordings (4.1 MB) restored and checked. Scratch database and bucket removed; dev data untouched. Backup took 5 s and the drill 17 s |
| Web smoke test | Built web image against the dev API: HTTPS 200 with all security headers, SPA fallback, gzip, `/health/live` 200, `/api` 401 without a token, HTTP → HTTPS 308 |
| Image pins | SeaweedFS pinned to 4.58 in both compose files (the version already running) |
| Documentation | Deployment guide, user guide, and a README with clone, install and production steps |

### Test results (executed 20 Dec 2026)

```
ruff / format / mypy --strict / eslint / tsc:  clean
pytest:    604 passed (Phase 11: 596 → now 604), coverage 94% (8945 statements)
vitest:    102 passed (frontend build verified inside the web image)
docker compose config (dev and prod): valid; caddy validate: valid
restore drill: passed; web image smoke test: passed
```

New tests: unsafe object keys cannot escape the backup folder. An export, import and verify
round trip covers incremental re-export, restoring from an older manifest, refusing damaged
files, and refusing to delete the live bucket.

### Not done (needs the product owner)
- Not deployed yet: needs a server, a domain and a pushed GitHub repository (CI runs on the
  first push).
- Monitoring (Prometheus and Grafana) is not included. Health endpoints and JSON logs are in
  place.
- On this small dev disk, SeaweedFS caps volumes at 24, and each bucket reserves about 7. The
  tests and the drill use at most one extra bucket.

---

## 14. Inputs needed from the product owner

| Needed by | Item | Default if not provided |
|---|---|---|
| Phase 6 | STT provider choice and API key | Real adapter built, but untested live (reported as skipped) |
| Phase 6 | 10–20 consented sample calls (English, Hindi, Telugu) | Accuracy benchmark not run; listed as a risk |
| Phase 7 | LLM provider choice and API key | Same as above |
| Phase 8 | One real QA scorecard | Use the example scorecard from the requirements |
| Phase 10 | Plan pricing (₹ per plan) | Plans seeded with limits; prices left unset (`NULL`) until decided |
| Phase 12 | GitHub repository; a server (4 GB) and a domain | CI workflow and deployment guide are ready; nothing deployed yet |
| Post-pilot | Payment gateway and SMTP credentials | Gateway disabled; email goes to Mailpit |
| Pre-launch | Legal review (DPA, privacy policy, terms; DPDP Act 2023) | Launch blocker |

---

## 15. Risks

| Risk | Mitigation |
|---|---|
| Ambitious scope | P0/P1/P2 priorities; P1 items move to after the pilot first; tests are not skipped |
| Telugu and code-mixed STT accuracy | Benchmark harness; swappable providers; confidence shown in the UI |
| AI QA disagrees with humans | Evidence verification, "insufficient evidence" state, overrides, calibration metric |
| Small dev machine (3 CPUs, 3.3 GB RAM, no GPU) | Lean compose stack (about 210 MB used); cloud STT; monitoring optional |
| Sensitive recordings | Private storage, RLS, audit, retention, consent capture, India-region default |

---

## 16. Session log

### Session 1: 2026-12-19
- Planning documents created. The server was cleaned up at the owner's request: unused `nk_labs` and `voice-bot` containers and images removed, with a backup at `/home/nithin/backups/nk_labs-20261219/`.
- Roadmap restructured into 12 phases and approved.
- **Phase 1 completed**; see the test results above.
- **Phase 2 completed**: schema, RLS, tenant runtime, repositories and documentation; 78 backend tests pass.
- **Phase 3 completed** (approved to start the same day): authentication, RBAC, employee management, frontend auth and Employees screens; 168 backend and 41 frontend tests pass, and the live end-to-end run passed. Waiting for approval to start Phase 4.
- **Phase 4 completed** (approved the same day): teams, branches, organization settings, agent profile, real supervisor scope, platform organization management; 211 backend and 59 frontend tests pass, and the live end-to-end run passed 27 of 27 steps. Waiting for approval to start Phase 5.
- **Phase 5 completed** (approved the same day): recording upload straight to storage, staging + final keys, ffprobe validation, duplicate detection, plan limits, playback with audit, deletion, Celery worker (validation, email, sweeps, retention, session cleanup), organization logo, Calls screens; 290 backend and 72 frontend tests pass, and the live end-to-end run passed 21 of 21 steps. ffmpeg on the host is still to be installed (`sudo apt install -y ffmpeg`). Waiting for approval to start Phase 6.

### Session 2: 2026-12-20
- Showed completed work in the browser with demo data; wrote COMPLETED_FEATURES.txt and PENDING_WORK.txt for the product owner.
- **Phase 6 built** (approved): the product owner chose "develop it dynamically, decide the model later". Added browser model selection (AI settings), one OpenAI-compatible adapter, the ffmpeg pipeline, speaker roles, transcripts, reprocess and transcript retention. 345 backend and 81 frontend tests pass, and the live run passed 11 of 11. Not marked ✅: a live run with a real speech-to-text model needs the product owner's model choice and key.
- **Phase 7 built** (approved task by task, 7.1–7.12): AI analysis with provider-agnostic models chosen in AI settings, evidence verification, number checks, code-measured metrics, background job with repair, insights screens. 519 backend and 90 frontend tests pass, and the live run passed 18 of 18. Not marked ✅ until a live run with a real analysis model.
- **Phase 8 built** (approved as one piece: "complete development, don't ask again"): QA scorecards with versions, AI scoring with verified evidence, code-computed scores, human review with append-only history, review queue. 567 backend and 96 frontend tests pass, and the live run passed 20 of 20. Not marked ✅ until AI scoring is checked with a real model. Waiting for approval to start Phase 9.
- **Phase 9 completed** (approved): supervisor dashboard with role-scoped analytics, agent leaderboard and team comparison, in-app and email notifications with dedupe and organization preferences, plan-usage and trial warnings. 581 backend and 99 frontend tests pass; the live Docker run moves to Phase 11 at the product owner's request. Waiting for approval to start Phase 10.
- **Phase 10 completed** (approved): usage ledger, subscription page, platform plan changes and trial expiry, CSV reports, failed-jobs monitor with retry, team performance. 588 backend and 102 frontend tests pass. Waiting for approval to start Phase 11.
- **Phase 11 completed** (approved): rate limits on every endpoint, storage race fixed, route security sweep, dependency scans clean, Docker golden path 16/16, 20-call load check all processed. 596 backend and 102 frontend tests pass. Waiting for approval to start Phase 12.
- **Phase 12 completed** (approved): production compose with Caddy HTTPS, web image, CI workflow, backup and restore scripts with a passing drill, deployment and user guides. 604 backend and 102 frontend tests pass. Committed and tagged `v1.0.0`; the GitHub remote is `Nithinkumar01/Call_mid_ai` (push needs the owner's credentials).

---

## 17. Known issues and technical debt

- ffmpeg isn't installed on the dev host yet; until it is, the recording tests need ffprobe/ffmpeg on PATH (see the Phase 5 test results).
- Long-call analysis needs a model with a large context window (see Phase 7).
- `updated_at` is refreshed by the ORM only. Raw SQL updates won't change it. Add a DB trigger if bulk SQL updates are introduced.
