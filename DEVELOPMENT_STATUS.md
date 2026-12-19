# CallMind AI — Development Status

> **Last updated:** 2026-12-19
> **Current phase:** Phases 1–2 complete. Waiting for approval to start Phase 3 (authentication, authorization and user management).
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
| 3 | Authentication, authorization, user management | ⬜ | Auth, permission and cross-tenant tests over every route | — |
| 4 | Organization, branch, team, agent management | ⬜ | Permission and tenant tests; screens work end to end | — |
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

## 4. Inputs needed from the product owner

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

## 5. Risks

| Risk | Mitigation |
|---|---|
| Ambitious scope | P0/P1/P2 priorities; P1 items move to after the pilot first; tests are not skipped |
| Telugu and code-mixed STT accuracy | Benchmark harness; swappable providers; confidence shown in the UI |
| AI QA disagrees with humans | Evidence verification, "insufficient evidence" state, overrides, calibration metric |
| Small dev machine (3 CPUs, 3.3 GB RAM, no GPU) | Lean compose stack (about 210 MB used); cloud STT; monitoring optional |
| Sensitive recordings | Private storage, RLS, audit, retention, consent capture, India-region default |

---

## 6. Session log

### Session 1: 2026-12-19
- Planning documents created. The server was cleaned up at the owner's request: unused `nk_labs` and `voice-bot` containers and images removed, with a backup at `/home/nithin/backups/nk_labs-20261219/`.
- Roadmap restructured into 12 phases and approved.
- **Phase 1 completed**; see the test results above.
- **Phase 2 completed**: schema, RLS, tenant runtime, repositories and documentation; 78 backend tests pass. Waiting for approval to start Phase 3.

---

## 7. Known issues and technical debt

- SeaweedFS image is not pinned (see Phase 1).
- `updated_at` is refreshed by the ORM only. Raw SQL updates won't change it. Add a DB trigger if bulk SQL updates are introduced.
