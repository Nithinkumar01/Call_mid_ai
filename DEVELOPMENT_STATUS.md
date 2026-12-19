# CallMind AI — Development Status

> **Last updated:** 2026-12-19
> **Current phase:** Phases 1–4 complete. Waiting for approval to start Phase 5 (call recording upload and storage, plus the Celery foundation).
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
| 5 | Call recording upload and storage (+ Celery foundation) | ⬜ | Upload tests against real storage; spoofed files rejected; cross-tenant URLs refused | — |
| 6 | Transcription and speaker identification | ⬜ | Pipeline tests; one live provider run | STT provider and key; consented sample calls |
| 7 | Conversation analysis and summaries | ⬜ | Tests with bad, partial and injected AI output; one live run | LLM provider and key |
| 8 | Configurable QA evaluation | ⬜ | Table-driven scoring tests; correction history | Real QA scorecard (optional) |
| 9 | Supervisor dashboard and analytics | ⬜ | Aggregates checked against seeded data | — |
| 10 | Reports, billing and subscription management | ⬜ | Report and plan-limit tests | Payment and email credentials (to switch them on) |
| 11 | Testing, security and performance | ⬜ | E2E golden path; full authorization sweep; load report | — |
| 12 | Docker deployment and production readiness | ⬜ | CI passes; restore drill tested; deployment guide | GitHub repo; cloud account |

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
- The SeaweedFS image is `latest`. Pin a digest before CI (Phase 12).
- Nginx and the frontend container come in Phase 12. Development uses the Vite proxy.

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

## 6. Inputs needed from the product owner

| Needed by | Item | Default if not provided |
|---|---|---|
| Phase 6 | STT provider choice and API key | Real adapter built, but untested live (reported as skipped) |
| Phase 6 | 10–20 consented sample calls (English, Hindi, Telugu) | Accuracy benchmark not run; listed as a risk |
| Phase 7 | LLM provider choice and API key | Same as above |
| Phase 8 | One real QA scorecard | Use the example scorecard from the requirements |
| Phase 10 | Plan pricing (₹ per plan) | Plans seeded with limits; prices left unset (`NULL`) until decided |
| Phase 12 | GitHub repository; cloud account | CI file written; AWS reference documentation |
| Post-pilot | Payment gateway and SMTP credentials | Gateway disabled; email goes to Mailpit |
| Pre-launch | Legal review (DPA, privacy policy, terms; DPDP Act 2023) | Launch blocker |

---

## 7. Risks

| Risk | Mitigation |
|---|---|
| Ambitious scope | P0/P1/P2 priorities; P1 items move to after the pilot first; tests are not skipped |
| Telugu and code-mixed STT accuracy | Benchmark harness; swappable providers; confidence shown in the UI |
| AI QA disagrees with humans | Evidence verification, "insufficient evidence" state, overrides, calibration metric |
| Small dev machine (3 CPUs, 3.3 GB RAM, no GPU) | Lean compose stack (about 210 MB used); cloud STT; monitoring optional |
| Sensitive recordings | Private storage, RLS, audit, retention, consent capture, India-region default |

---

## 8. Session log

### Session 1: 2026-12-19
- Planning documents created. The server was cleaned up at the owner's request: unused `nk_labs` and `voice-bot` containers and images removed, with a backup at `/home/nithin/backups/nk_labs-20261219/`.
- Roadmap restructured into 12 phases and approved.
- **Phase 1 completed**; see the test results above.
- **Phase 2 completed**: schema, RLS, tenant runtime, repositories and documentation; 78 backend tests pass.
- **Phase 3 completed** (approved to start the same day): authentication, RBAC, employee management, frontend auth and Employees screens; 168 backend and 41 frontend tests pass, and the live end-to-end run passed. Waiting for approval to start Phase 4.
- **Phase 4 completed** (approved the same day): teams, branches, organization settings, agent profile, real supervisor scope, platform organization management; 211 backend and 59 frontend tests pass, and the live end-to-end run passed 27 of 27 steps. Waiting for approval to start Phase 5.

---

## 9. Known issues and technical debt

- SeaweedFS image is not pinned (see Phase 1).
- Auth endpoints are rate limited, but general API endpoints aren't yet (planned with the Phase 11 security sweep).
- `updated_at` is refreshed by the ORM only. Raw SQL updates won't change it. Add a DB trigger if bulk SQL updates are introduced.
