# CallMind AI — Technical Architecture

> **Status:** Baseline for MVP (v0.1)
> **Last updated:** 2026-12-19
> **Related:** [MASTER_REQUIREMENTS.md](MASTER_REQUIREMENTS.md) · [DEVELOPMENT_STATUS.md](DEVELOPMENT_STATUS.md)

**Guiding principle:** a **modular monolith** (one FastAPI codebase, one Celery codebase, one PostgreSQL database) with clean internal boundaries. It is simple to build, test and operate for the MVP, and each module can be split out later if measured load requires it.

---

## 1. System context

```
                         ┌──────────────────────────────┐
  Browser (React SPA) ──▶│  Nginx (TLS, static, proxy)  │
                         └──────────────┬───────────────┘
                                        │ /api/*
 Telephony system ──(API key + HMAC)──▶ │
                         ┌──────────────▼───────────────┐        ┌──────────────┐
                         │  FastAPI API (stateless, N×) │──────▶ │ PostgreSQL   │
                         │  auth · RBAC · tenancy · CRUD│◀────── │ (RLS on)     │
                         └───┬───────────────┬──────────┘        └──────▲───────┘
            presigned URLs   │               │ enqueue                 │
                ┌────────────▼──┐      ┌─────▼──────┐                  │
  Browser ─PUT─▶│ Object storage│      │   Redis    │ broker, cache,   │
  (direct)      │ S3 / MinIO    │      │            │ rate limits      │
                └───────▲───────┘      └─────┬──────┘                  │
                        │                    │                         │
                ┌───────┴────────────────────▼─────────────────────────┴──┐
                │ Celery workers (N×) — queues: default · stt · llm        │
                │ normalize(ffmpeg) → STT → diarize → LLM analysis → QA    │
                └───────────────┬──────────────────────┬──────────────────┘
                                │                      │
                     ┌──────────▼─────────┐  ┌─────────▼──────────┐
                     │ STT provider       │  │ LLM provider       │
                     │ (cloud / local)    │  │ (via adapter)      │
                     └────────────────────┘  └────────────────────┘
```

---

## 2. Technology choices

| Layer | Choice | Notes |
|---|---|---|
| API | Python 3.12+ (dev box has 3.14; Docker image pins 3.12), FastAPI, Uvicorn | Async endpoints |
| ORM and DB | SQLAlchemy 2.x (async, `asyncpg`), PostgreSQL 16 | Alembic migrations |
| Validation | Pydantic v2, `pydantic-settings` | All config from env |
| Auth | `argon2-cffi`, `PyJWT` | Refresh tokens are opaque and stored hashed |
| Jobs | Celery 5 + Redis 7 | Tasks run the async services with `asyncio.run` and a pool-less engine, so workers reuse the API's tenant-aware repositories and RLS path (decided in Phase 5) |
| Audio | ffmpeg / ffprobe | In the worker image |
| Storage | S3 API (`boto3`); SeaweedFS locally (MinIO images are no longer published); GCS adapter later | Private buckets |
| Frontend | React 18, TypeScript, Vite, Tailwind, React Router, TanStack Query, Recharts, React Hook Form + Zod | |
| Tests | pytest, pytest-asyncio, httpx, testcontainers or compose Postgres; Vitest + Testing Library; Playwright | Tests run on a real Postgres so RLS is exercised |
| Quality | ruff, mypy, eslint, tsc | CI gates |
| Infra | Docker, Docker Compose, Nginx, GitHub Actions; Prometheus + Grafana (optional compose profile) | No Kubernetes in the MVP |

---

## 3. Repository layout

```
callmind-ai/
├── MASTER_REQUIREMENTS.md · ARCHITECTURE.md · DEVELOPMENT_STATUS.md · README.md
├── .env.example
├── backend/
│   ├── app/
│   │   ├── main.py                # app factory, middleware, routers
│   │   ├── core/                  # config, security, db engine/session, logging, errors, tenancy context
│   │   ├── api/v1/                # routers only: parse request → call service → return schema
│   │   │   ├── deps.py            # get_db, get_current_user, require_permission, tenant scope
│   │   │   └── routes/            # auth, orgs, users, teams, branches, calls, evaluations, analytics, ...
│   │   ├── models/                # SQLAlchemy ORM models
│   │   ├── schemas/               # Pydantic request/response DTOs
│   │   ├── repositories/          # DB access; TenantRepository base enforces organization_id
│   │   ├── services/              # business logic, transactions, authorization rules
│   │   ├── ai/
│   │   │   ├── stt/               # STTProvider interface + adapters (mock, faster_whisper, cloud…)
│   │   │   ├── llm/               # LLMProvider interface + adapters (mock, anthropic, openai_compat)
│   │   │   ├── prompts/           # versioned prompt templates
│   │   │   ├── schemas.py         # Pydantic output contracts for AI
│   │   │   └── evidence.py        # evidence verification against transcript
│   │   ├── integrations/          # storage (s3, gcs), email, payments, telephony
│   │   ├── workers/               # celery_app, tasks/pipeline.py, tasks/maintenance.py
│   │   ├── middleware/            # request-id, security headers, rate limiting, access log
│   │   └── utils/
│   ├── alembic/                   # migrations (incl. RLS policies)
│   ├── tests/  (unit/, integration/, tenancy/, ai/, workers/)
│   ├── pyproject.toml · requirements*.txt · Dockerfile
├── frontend/
│   └── src/ (components/ pages/ layouts/ services/ hooks/ contexts/ types/ lib/)
├── infrastructure/
│   ├── docker-compose.yml · docker-compose.prod.yml
│   ├── nginx/  · monitoring/ (prometheus.yml, grafana dashboards)
│   └── postgres/init/ (roles for app & migrations)
├── e2e/ (Playwright)
├── .github/workflows/ci.yml
└── docs/ (architecture.md, database-design.md, api-documentation.md, deployment.md, security.md)
```

### 3.1 Backend layering rules

```
routes  →  services  →  repositories  →  models / DB
   │           │
   │           └──→ integrations (storage, email, payments), ai, workers.enqueue
   └── schemas (in/out)
```

- Routes contain **no** business logic and no direct DB queries.
- Services own transactions and authorization decisions beyond "has permission X".
- Repositories are the **only** code that builds queries. Tenant repositories add `organization_id` to every query.
- AI code is pure: transcript in, validated Pydantic object out, with no DB access. That keeps it unit-testable.

---

## 4. Multi-tenancy design (defense in depth)

Model: **shared database, shared schema, `organization_id` on every tenant table.**

**Layer 1, the request context.** `get_current_user` decodes the JWT, loads the user, checks that the user and organization are active, and stores `TenantContext(org_id, user_id, roles, permissions)` in a `ContextVar`. The client never supplies `org_id`.

**Layer 2, the repository.** `TenantRepository[Model]` injects `WHERE organization_id = :ctx_org` into every select, update and delete, and sets `organization_id` on insert. There is no un-scoped query method on tenant repositories.

**Layer 3, PostgreSQL RLS.**
- The app connects as role `callmind_app` (not the owner, `NOBYPASSRLS`). Migrations run as `callmind_owner`.
- At the start of every transaction the session runs `SET LOCAL app.current_org_id = '<uuid>'` (and `app.is_platform_admin`).
- Every tenant table has `ENABLE` + `FORCE ROW LEVEL SECURITY` with a policy:

```sql
CREATE POLICY tenant_isolation ON calls
  USING (organization_id = current_setting('app.current_org_id', true)::uuid)
  WITH CHECK (organization_id = current_setting('app.current_org_id', true)::uuid);
```

- If the setting is missing, `current_setting(..., true)` returns NULL, so **zero rows** come back. The system fails closed.
- Platform Super Admin endpoints use a separate, audited code path with an explicit `platform_admin` policy, limited to organization metadata and aggregates by default.
- Celery tasks receive `organization_id` in the payload and set the same context before touching the DB.

**Layer 4, storage.** Keys look like `org/{org_id}/recordings/{yyyy}/{mm}/{recording_id}.{ext}`. Signed URLs are issued only by a service that has already loaded the record through a tenant repository.

**Layer 5, tests.** `tests/tenancy/` creates two organizations and asserts, for every route in the OpenAPI schema, that cross-tenant IDs return 404 (not 403, to avoid leaking that the record exists). It also asserts that raw SQL run under RLS with the wrong org context returns nothing.

---

## 5. Authentication and authorization

| Item | Design |
|---|---|
| Password hashing | Argon2id (`argon2-cffi` defaults tuned) and a password policy (min 10 chars, breach-list check P1) |
| Access token | JWT HS256 (key from env; can move to RS256), 15 min, claims: `sub`, `org`, `sid`, `roles`, `type=access` |
| Refresh token | Random 256-bit opaque token; the DB stores its SHA-256 in `user_sessions`; 30-day sliding window; sent as an **httpOnly, Secure, SameSite=Strict cookie** scoped to `/api/v1/auth` |
| Rotation | Each refresh issues a new token and marks the old one used. A reused token revokes the entire session family and writes an audit event. |
| Revocation | Logout revokes the session. Access tokens carry `sid`; a Redis deny-list of revoked `sid`s covers the remaining ≤15 min. |
| Password reset | Single-use token (hashed in the DB), 30 min expiry, all sessions revoked on reset. The response is the same whether or not the email exists. |
| Rate limiting | Redis sliding window: login 5/min per IP+email and 20/min per IP; register and reset 3/min per IP; general API per user and per tenant |
| RBAC | `roles`, `permissions`, `role_permissions`, `user_roles`. Endpoints declare `Depends(require_permission("calls:read"))`. Data scope (own, team or org) is resolved in services. |
| CSRF | The access token travels in the `Authorization` header (memory only, not localStorage). The refresh cookie is SameSite=Strict and the refresh endpoint also requires a custom header. |

Built-in system roles are seeded: `platform_admin`, `org_admin`, `supervisor`, `agent`. Custom roles per org are P2; the schema already allows them (`roles.organization_id` nullable for system roles).

---

## 6. Data model

All primary keys are UUIDv7-style UUIDs: time-ordered, which suits index locality. Every table has `created_at` and `updated_at` (timestamptz). Soft deletion uses `deleted_at` where noted. The implemented schema, RLS model and migration rules are documented in [docs/database-design.md](docs/database-design.md).

### 6.1 Entity overview

```
organizations ─┬─< branches
               ├─< users ─┬─< user_roles >── roles ─< role_permissions >── permissions
               │          ├─< user_sessions
               │          └── agents (1:1 profile for agent users)
               ├─< teams ─< team_members (user, role_in_team: agent|supervisor)
               ├─< calls ─┬── recordings (1:1 current; audio in object storage)
               │          ├── transcripts ─< transcript_segments
               │          ├── ai_insights
               │          ├─< processing_jobs ─< processing_job_stages
               │          └─< evaluations ─< evaluation_scores ─< evaluation_evidence
               │                         └─< evaluation_corrections
               ├─< evaluation_templates ─< evaluation_criteria   (versioned)
               ├── subscriptions >── plans
               ├─< usage_records
               ├─< notifications
               ├─< integrations (api keys hashed, webhook secrets encrypted)
               └─< audit_logs
```

### 6.2 Core tables (key columns)

| Table | Key columns | Constraints and indexes |
|---|---|---|
| `organizations` | id, name, slug, industry, country, timezone, default_language, status, settings JSONB, retention_days_audio, retention_days_transcript, deleted_at | unique(slug); idx(status) |
| `plans` | id, code, name, price_monthly_minor, currency, limits JSONB (seats, minutes, storage_gb, retention_max), features JSONB, is_active | unique(code); global table, not tenant-scoped |
| `subscriptions` | id, organization_id, plan_id, status, trial_ends_at, current_period_start/end, gateway, gateway_customer_id, gateway_subscription_id | one active per org (partial unique) |
| `branches` | id, organization_id, name, code, address, deleted_at | unique(org, code) |
| `users` | id, organization_id (NULL for platform admins), email, password_hash, full_name, phone, employee_code, branch_id, status, last_login_at, failed_login_count, locked_until, deleted_at | unique(lower(email)) where not deleted; unique(org, employee_code) |
| `roles` | id, organization_id NULL, code, name, is_system | unique(org, code) |
| `permissions` | id, code (e.g. `calls:read`), description | unique(code) |
| `role_permissions`, `user_roles` | composite PKs | |
| `user_sessions` | id, user_id, organization_id, refresh_token_hash, family_id, user_agent, ip, expires_at, revoked_at, replaced_by | idx(refresh_token_hash), idx(user_id) |
| `password_reset_tokens` | id, user_id, token_hash, expires_at, used_at | |
| `agents` | user_id PK/FK, organization_id, supervisor_id, primary_team_id, languages text[], hire_date, status | idx(org, primary_team_id) |
| `teams` | id, organization_id, branch_id, name, description, archived_at | unique(org, name) |
| `team_members` | team_id, user_id, organization_id, member_role | PK(team_id, user_id) |
| `calls` | id, organization_id, agent_id, team_id (snapshot), branch_id, external_id, customer_ref, direction, started_at, duration_seconds, language, status, source (upload/api/webhook), consent_confirmed, tags text[], deleted_at | unique(org, external_id); idx(org, started_at DESC), idx(org, agent_id, started_at), idx(org, status) |
| `recordings` | id, organization_id, call_id, storage_key, original_filename, mime_type, size_bytes, sha256, channels, sample_rate, duration_seconds, upload_status, deleted_at (retention) | unique(org, sha256) |
| `transcripts` | id, organization_id, call_id, provider, model, language, confidence, full_text, word_count, redacted bool | unique(call_id) |
| `transcript_segments` | id, organization_id, transcript_id, seq, speaker (`agent`/`customer`/`unknown`), speaker_confidence, start_ms, end_ms, text, confidence | unique(transcript_id, seq) |
| `ai_insights` | id, organization_id, call_id, summary_short, summary_detailed, intent, customer_sentiment, sentiment_score, sentiment_trajectory JSONB, agent_tone, resolution_status, follow_up_required, follow_up_actions JSONB, escalation_detected, keywords text[], objections JSONB, complaints JSONB, highlights JSONB, provider, model, prompt_version, input_tokens, output_tokens, cost_usd_micros | unique(call_id); GIN(keywords) |
| `evaluation_templates` | id, organization_id, name, description, version, is_default, status (draft/active/archived), parent_template_id, max_score | unique(org, name, version) |
| `evaluation_criteria` | id, organization_id, template_id, seq, name, description, guidance, max_points, criterion_type (scored/boolean), is_mandatory, failure_action (cap/zero/flag), allow_na | |
| `evaluations` | id, organization_id, call_id, template_id, status (ai_pending/ai_completed/in_review/finalized/failed), ai_total_score, final_total_score, mandatory_failed bool, reviewed_by, finalized_at, model, prompt_version | unique(call_id, template_id) |
| `evaluation_scores` | id, organization_id, evaluation_id, criterion_id, ai_points, ai_result (met/not_met/na/insufficient_evidence), ai_explanation, final_points, final_result | unique(evaluation_id, criterion_id) |
| `evaluation_evidence` | id, organization_id, evaluation_score_id (or insight_id), segment_id, quote, verified bool | |
| `evaluation_corrections` | id, organization_id, evaluation_score_id, corrected_by, old_points, new_points, reason, created_at | append-only |
| *As built (Phase 8)* | `qa_templates` (name, status, is_default, current_version) → immutable `qa_template_versions` (criteria as a JSONB snapshot, max_score, critical_fail_mode zero/cap, cap_percent) instead of a separate `evaluation_criteria` table; evidence is stored on `evaluation_scores.ai_evidence` (verified quotes only) instead of `evaluation_evidence`; `evaluation_corrections` records override/finalize/reopen per evaluation with before/after, made append-only by REVOKE UPDATE/DELETE/TRUNCATE from the app role. Reason: a version must never change once used, and one snapshot row is simpler to keep immutable than many criteria rows. | |
| `processing_jobs` | id, organization_id, call_id, status, current_stage, attempts, idempotency_key, error_code, error_message, started_at, finished_at, cost_usd_micros | unique(idempotency_key); idx(status) |
| `processing_job_stages` | id, job_id, organization_id, stage, status, attempts, started_at, finished_at, output_ref, error | unique(job_id, stage) |
| `usage_records` | id, organization_id, call_id, metric (stt_seconds/llm_input_tokens/llm_output_tokens/storage_bytes), quantity, unit_cost_micros, period (yyyy-mm), occurred_at | idx(org, period, metric) |
| `payments` | id, organization_id, subscription_id, gateway, gateway_payment_id, amount_minor, currency, status, verified_at, raw JSONB | unique(gateway, gateway_payment_id) |
| `notifications` | id, organization_id, user_id, type, title, body, link, read_at | idx(user_id, read_at) |
| `integrations` | id, organization_id, type, name, config JSONB, api_key_hash, api_key_prefix, webhook_secret_enc, status, last_used_at | unique(api_key_prefix) |
| `audit_logs` | id, organization_id NULL, actor_user_id, actor_type, action, resource_type, resource_id, ip, user_agent, request_id, metadata JSONB, created_at | append-only (UPDATE/DELETE revoked from app role); idx(org, created_at DESC) |

**Note on requirement naming.** The requirements list `agents` and `recordings` separately from `users` and `calls`. In this design, `users` holds identity and login, `agents` holds the agent-specific profile, `calls` holds the business event and `recordings` holds the audio artifact. That separation leaves room for future cases such as a call with several recording files or a re-upload.

### 6.3 Database growth path (not built in the MVP)

- Partition `transcript_segments`, `usage_records` and `audit_logs` by month when they pass about 50M rows.
- Pre-aggregated analytics table (`daily_agent_stats`) refreshed by a Celery beat task once dashboard queries exceed their targets. Start with indexed queries and measure.
- Read replica for analytics and reports.

---

## 7. Recording upload flow

```
1. POST /calls/uploads            → validates metadata, plan limits, consent flag
                                     creates call(status=uploading) + recording(upload_status=pending)
                                     returns presigned PUT (≤100MB) or multipart upload id + part URLs
2. Browser PUTs directly to S3/MinIO (API never proxies audio)
3. POST /calls/{id}/uploads/complete → server HEADs object (size), streams first bytes to check magic,
                                     enqueues pipeline with idempotency_key = recording.sha256 or recording.id
4. Worker: ffprobe validates real format/duration → rejects & deletes object if invalid
```

Playback: `GET /calls/{id}/recording-url` → authorization check → audit `recording.accessed` → presigned GET (5 min, `Content-Disposition: inline`).

---

## 8. AI processing pipeline

### 8.1 Orchestration

A Celery **chain** of stage tasks, each keyed by `(job_id, stage)`:

| Stage | Queue | Does | Idempotency |
|---|---|---|---|
| `validate_normalize` | default | ffprobe; ffmpeg → 16 kHz PCM (per channel if stereo) into temp storage | skip if stage completed and the output exists |
| `transcribe` | stt | STTProvider.transcribe → segments | upsert transcript by call_id |
| `diarize_label` | stt / llm | channel mapping, or diarization plus role labeling | overwrite segment speakers |
| `analyze` | llm | LLM insights (structured) + evidence verification | upsert ai_insights by call_id |
| `evaluate` | llm | QA scoring per active template | upsert evaluation by (call, template) |
| `finalize` | default | usage records, call status=completed, notifications, cleanup of temp audio | usage rows unique by (job, metric) |

- Retries: `autoretry_for=(TransientError,)`, exponential backoff with jitter, max 5 for providers. `PermanentError` fails immediately.
- `acks_late=True` and `reject_on_worker_lost=True`, so work isn't lost if a worker crashes.
- Worker concurrency is set per queue through env (`CELERY_STT_CONCURRENCY`, ...).
- Every stage transition is written to `processing_job_stages`, and an API endpoint exposes it.
- Celery beat runs retention deletion, stuck-job detection (stuck over N minutes leads to fail-and-alert), and the trial-expiry check.

### 8.2 Provider abstraction

```python
class STTProvider(Protocol):
    name: str
    def transcribe(self, audio: AudioInput, opts: STTOptions) -> STTResult: ...
    # STTResult: language, confidence, segments[ (start_ms,end_ms,text,confidence,channel|speaker) ], billed_seconds

class LLMProvider(Protocol):
    name: str
    def generate_structured(self, prompt: RenderedPrompt, schema: type[BaseModel],
                            opts: LLMOptions) -> LLMResult[BaseModel]: ...
    # LLMResult: parsed, raw_text, input_tokens, output_tokens, model, latency_ms
```

- A registry selects adapters by env: `STT_PROVIDER=mock|faster_whisper|deepgram|google|openai|sarvam`, `LLM_PROVIDER=mock|anthropic|openai_compat`, with the model name from env as well. Only `mock` plus one real adapter of each kind are built in the MVP; the rest are added when credentials exist.
- **Mock providers** are deterministic (for example, they return fixture transcripts keyed by file hash). They drive tests and local development, and they are never presented as real results. A mock result is flagged `provider="mock"` in the DB and UI.
- Telugu and Hindi: no single model is assumed to be best. A small **benchmark harness** (`backend/scripts/stt_benchmark.py`) measures WER on a labeled sample before the provider is chosen for the pilot.

### 8.3 Structured output and hallucination controls

1. Prompts give the transcript as numbered segments: `[S12][customer 00:41] ...`.
2. The model must return JSON matching a Pydantic schema, using the provider's tool-use or JSON mode where available.
3. Parse, then `model_validate`. On failure, one repair attempt with the validation errors; after that a `PermanentError("invalid_ai_output")`.
4. **Evidence verification** (`ai/evidence.py`): every cited `segment_id` must exist, and each `quote` must fuzzy-match (normalized, ≥0.85 ratio) text inside that segment. Unverified evidence is dropped and the criterion is marked `insufficient_evidence` for supervisor review. It is never silently accepted.
5. Compliance criteria produce "adherence indicators" with evidence only. The UI copy never says "compliant".
6. Every output stores `provider`, `model`, `prompt_version` and token counts, so results are reproducible and costs can be audited.
7. Transcript text is treated as **untrusted data** in prompts: it is delimited, and the system prompt tells the model to ignore instructions inside it. This guards against prompt injection by callers.

### 8.4 Cost tracking

`usage_records` rows are written per stage, and unit prices come from a config table or env (they are not hardcoded in logic). Cost per call is rolled up into `processing_jobs.cost_usd_micros`. Plan enforcement reads the monthly minutes aggregate (cached in Redis, with the DB as the source of truth).

---

## 9. API design

- Base path `/api/v1`. OpenAPI at `/api/docs` (disabled or protected in production).
- Resource-oriented REST and JSON. Lists use `?page=&page_size=` (max 100) with `{items, total, page, page_size}`. High-volume lists (calls, segments) also support keyset pagination (`?cursor=`).
- Errors use one shape: `{ "error": { "code": "not_found", "message": "...", "request_id": "..." } }`.
- Idempotency: `Idempotency-Key` header supported on upload-complete and integration ingestion.
- Main route groups: `auth`, `me`, `organization`, `branches`, `users`, `agents`, `teams`, `calls`, `transcripts`, `insights`, `evaluation-templates`, `evaluations`, `analytics`, `reports`, `subscription`, `usage`, `notifications`, `integrations`, `audit-logs`, `platform/*` (Super Admin), `health/*`, `metrics` (internal only).

---

## 10. Frontend architecture

- Vite SPA; routes are lazy-loaded per page.
- `AuthContext` keeps the access token **in memory**. A silent refresh runs at boot and on 401 through an axios/fetch interceptor with a single-flight refresh.
- TanStack Query handles all server state (query keys are scoped by org; cache cleared on logout). No duplicated global store.
- `RequirePermission` guards routes and UI elements. This is UX only; the backend enforces the real permissions.
- Design system: Tailwind plus a small set of in-house primitives (Button, Input, Select, Dialog, Table, Badge, Card, EmptyState, ErrorState, Skeleton) built on accessible headless components (Radix or Headless UI). Visual style is neutral and dense, like enterprise tools such as Linear or Stripe.
- Pages: Login, Register, Forgot/Reset password, Dashboard, Calls (list, upload), Call detail (audio player synced with the transcript, insights, evaluation and review), Employees, Teams, Agent performance, Analytics, Reports, QA templates, Organization settings, Subscription, Notifications, Platform admin (orgs, failures, plans).
- Types are generated from the OpenAPI schema (`openapi-typescript`), so the frontend and backend contracts can't drift.

---

## 11. Infrastructure

### 11.1 Local (Docker Compose)

| Service | Image | Notes |
|---|---|---|
| `postgres` | postgres:16-alpine | init script creates `callmind_owner` and `callmind_app` roles |
| `redis` | redis:7-alpine | broker, cache, rate limits |
| `storage` | chrislusf/seaweedfs (S3 API) | bucket created by `python -m app.cli ensure-storage` in `bootstrap` |
| `bootstrap` | backend image | one-off: `alembic upgrade head` and `ensure-storage` |
| `api` | backend image | starts after `bootstrap` completes |
| `worker` | backend image (+ffmpeg) | `celery -A app.workers.celery_app worker -Q default,stt,llm` |
| `beat` | backend image | scheduler |
| `frontend` | node build → nginx static | |
| `nginx` | nginx:alpine | `/` → SPA, `/api` → api, upload size limits, security headers |
| `mailpit` | axllent/mailpit | catches development email |
| `prometheus`, `grafana` | profile `monitoring` | optional, to keep RAM low on the 3.3 GB dev machine |

### 11.2 Production (reference: AWS, India region)

- API and workers as containers on ECS Fargate (or EC2 with Compose for the pilot), behind an ALB with TLS (ACM).
- RDS PostgreSQL (Multi-AZ later, PITR on), ElastiCache Redis, S3 with SSE-KMS and lifecycle rules, SES for email, Secrets Manager for secrets.
- Scale the API on CPU and workers on queue depth. Cloud STT means workers need no GPU.
- Backups: automated RDS snapshots, PITR for 7–35 days, S3 versioning on the recordings bucket (with retention deletes honored), and a restore drill documented in `docs/deployment.md`.

### 11.3 CI/CD (GitHub Actions)

`lint → typecheck → backend tests (Postgres + Redis services) → frontend tests → build images → e2e (compose) → push images (main) → deploy (manual approval)`

---

## 12. Observability

- **Logs:** JSON (structlog) with `request_id`, `org_id`, `user_id`, `job_id`. Transcripts, audio URLs, passwords and tokens are never logged.
- **Metrics:** `/metrics` (Prometheus): HTTP RED metrics, Celery queue depth, job duration per stage, job failures by error code, AI tokens and cost, STT seconds.
- **Alerts (P1):** job failure rate above 5% over 15 min, queue age above 10 min, 5xx rate above 1%, DB connections above 80%.
- **Tracing:** OpenTelemetry hooks in place; exporter optional (P2).

---

## 13. Security architecture summary

| Threat | Control |
|---|---|
| Cross-tenant access | Context-derived tenant, scoped repositories, RLS (fail closed), tests over every route |
| Credential stuffing | Rate limits, lockout, Argon2id, audit |
| Token theft | Short access TTL, in-memory access token, httpOnly refresh cookie, rotation and reuse detection |
| Malicious upload | Size limit at Nginx and presign, magic-byte and ffprobe checks, no execution, storage on a separate domain |
| Recording leakage | Private bucket, 5-min signed URLs, access audited, retention deletion |
| Prompt injection via transcript | Delimited untrusted input, schema-constrained output, evidence verification |
| SQL injection | ORM and bound parameters only; no string-built SQL |
| Secrets exposure | Env and secret manager, `.env` git-ignored, secret scanning in CI |
| Webhook forgery | HMAC-SHA256 signatures with timestamp (5-min window), constant-time compare |

Details go in `docs/security.md`, including the backup, recovery and incident-response outline.

---

## 14. Architecture decision records (summary)

| ADR | Decision | Reason |
|---|---|---|
| 001 | Modular monolith | Fastest path to a reliable MVP; clear module boundaries keep a later split possible |
| 002 | Shared schema + `organization_id` + RLS | Cheapest to operate, with strong isolation through defense in depth; dedicated DB per tenant is possible later for enterprise |
| 003 | Async FastAPI + sync Celery workers | Async I/O suits the API; Celery is simpler and more robust with sync code |
| 004 | Direct-to-storage uploads | Keeps the API stateless and memory-light; supports files of hundreds of MB |
| 005 | Provider adapters + mock providers | No vendor lock-in; tests run without credentials and never fake real results |
| 006 | Opaque rotating refresh tokens in DB | Revocable sessions; reuse detection |
| 007 | Evidence verification layer | AI claims must be traceable to transcript text |
| 008 | Real Postgres in tests | RLS and constraints can't be tested on SQLite |

---

### As built: deployment (Phase 12)

- **Reverse proxy:** Caddy (`caddy:2-alpine`, in the `web` image with the built React app)
  instead of Nginx. Caddy gets and renews Let's Encrypt certificates on its own, which removes
  a certbot container and its cron job. It provides what the Nginx row above describes:
  `/` → SPA, `/api` → api, security headers and a CSP, plus a 2 GB body limit on the
  optional storage site. Configuration is in `infrastructure/caddy/`.
- **Scheduler:** in production Celery beat runs as its own `beat` service, so there is
  exactly one scheduler whatever the number of workers. Development still embeds it in the
  worker (`-B`).
- **Monitoring:** the Prometheus and Grafana profile is not included yet. Health is in
  `/health/live` and `/health/ready`, and logs are JSON with rotation.
- See `docs/deployment-guide.md`.
