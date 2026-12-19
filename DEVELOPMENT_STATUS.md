# CallMind AI — Development Status

> **Last updated:** 2026-12-19
> **Current phase:** Phase 2, database design and multi-tenant architecture (in progress)
> **Related:** [MASTER_REQUIREMENTS.md](MASTER_REQUIREMENTS.md) · [ARCHITECTURE.md](ARCHITECTURE.md)

This file is the progress log. It is updated at the end of every phase and session, so that work can resume from here in any later session. Work proceeds **one phase at a time**, and each phase needs the product owner's approval before the next one starts.

Status legend: ⬜ not started · 🟨 in progress · ✅ done (tests executed and passing) · ⏸ deferred (with reason) · ⚠️ blocked

A phase is only marked ✅ when its automated tests have **actually been run** and the output is recorded below.

---

## 1. Roadmap (approved 2026-12-19)

| # | Phase | Status | Exit gate | Needs from product owner |
|---|---|---|---|---|
| 1 | Foundation and architecture | ✅ | Stack starts; `/health/ready` checks the real database, Redis and storage; API docs load; tests pass | — |
| 2 | Database design and multi-tenancy | 🟨 | Migrations apply and roll back; tenant A cannot see tenant B even with raw SQL | — |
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

## 3. Phase 2: Database design and multi-tenancy 🟨

Planned scope:
- SQLAlchemy base mixins: UUIDv7 keys, timestamps, soft delete, tenant column.
- Core models: organizations, plans, subscriptions, branches, users, roles, permissions, role_permissions, user_roles, user_sessions, password_reset_tokens, audit_logs.
- Alembic migrations: the schema; RLS (`ENABLE` + `FORCE`, fail-closed policies); reference seed data.
- Tenant context applied per transaction (`set_config(..., is_local => true)`), plus `TenantRepository`.
- Tests: migration round trip, a schema-drift check, an RLS guard over every tenant table, cross-tenant isolation (ORM and raw SQL), and constraints.

---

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

---

## 7. Known issues and technical debt

- SeaweedFS image is not pinned (see Phase 1).
