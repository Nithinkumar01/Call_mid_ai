# CallMind AI — Master Requirements

> **Status:** Approved baseline for MVP development
> **Last updated:** 2026-12-19
> **Owner:** Product / Engineering
> **Related:** [ARCHITECTURE.md](ARCHITECTURE.md) · [DEVELOPMENT_STATUS.md](DEVELOPMENT_STATUS.md)

This document is the single source of truth for **what** CallMind AI must do. [ARCHITECTURE.md](ARCHITECTURE.md) describes **how** it is built. Every requirement has an ID (e.g. `AUTH-03`) so the code, tests and status tracking can refer to it.

Priority levels:

- **P0**: required for the pilot MVP. The pilot cannot run without it.
- **P1**: required for the commercial launch. Built in the MVP if time allows; otherwise it goes first after the pilot.
- **P2**: planned for later. The design must allow it, but it is not built now.

---

## 1. Product vision

CallMind AI is a **multi-tenant B2B SaaS** for contact-center intelligence. Organizations upload or stream call recordings. The platform transcribes each call, analyzes the conversation with AI, scores agents against the organization's own QA criteria, and shows the results to supervisors and admins in dashboards and reports.

### 1.1 Problem

Contact centers handle thousands of calls a day. Manual QA usually covers only 1–3% of calls, is slow, varies from reviewer to reviewer, and is expensive. Supervisors don't see sentiment trends, recurring complaints or compliance gaps until customers escalate.

### 1.2 Target customers (initial)

| Segment | Typical size | Primary value |
|---|---|---|
| BPO / call centers | 50–1,000 agents | QA coverage, agent coaching, client SLA reports |
| In-house customer support | 10–300 agents | Complaint trends, resolution rate |
| Hospitals / healthcare | 20–200 staff | Patient-call handling, appointment and complaint tracking |
| Schools / education | 10–100 staff | Admissions and parent-call quality |
| Banking / financial services | 50–1,000 agents | Script and disclosure adherence, escalations |
| Real estate | 10–200 agents | Lead qualification, objection handling |

### 1.3 Success metrics for the pilot

- One or more pilot organizations onboarded, with real (consented) recordings processed end to end.
- At least 95% of valid uploads complete processing without manual intervention.
- Median processing time under 2× the call duration for calls up to 15 minutes, excluding queue wait.
- Supervisors agree with AI QA scores within ±10 points on 80% or more of a reviewed sample. This is measured during the pilot, not assumed.
- No cross-tenant data access, verified by automated isolation tests.

### 1.4 Non-goals for the MVP

- Real-time (live) call transcription and agent assist (P2).
- Native connectors for specific telephony vendors. The MVP ships a generic webhook and API integration (§6.5).
- Running a live payment gateway without real merchant credentials (§6.11).
- Kubernetes, multi-region or a microservices split.
- Native mobile apps.

---

## 2. Users and roles

| Role | Scope | Summary |
|---|---|---|
| **Platform Super Admin** | Whole platform | Manages organizations, plans, platform settings and failure monitoring. Does not routinely read tenant call content; when it must, access goes through an audited path. |
| **Organization Admin** | One organization | Manages settings, employees, teams, branches, QA templates, integrations and the subscription. |
| **Supervisor** | Assigned teams in one organization | Monitors agents, reviews and corrects evaluations, generates reports. |
| **Agent** | Self | Sees their own calls, feedback and performance only. |

### 2.1 Permission matrix (P0)

| Capability | Super Admin | Org Admin | Supervisor | Agent |
|---|:-:|:-:|:-:|:-:|
| Create, suspend or activate organizations | ✅ | – | – | – |
| Manage plans and platform config | ✅ | – | – | – |
| View platform-wide usage and failures | ✅ | – | – | – |
| Edit organization settings and branches | – | ✅ | – | – |
| Manage employees and teams | – | ✅ | – | – |
| Configure QA templates | – | ✅ | – | – |
| Upload recordings | – | ✅ | ✅ | – (configurable) |
| View calls and transcripts | audited only | all in org | assigned teams | own only |
| Correct AI evaluations | – | ✅ | assigned teams | – |
| View analytics | platform aggregate | org | assigned teams | self |
| Export reports | – | ✅ | assigned teams | – |
| Manage subscription and billing | ✅ | ✅ | – | – |
| View audit logs | ✅ | org only | – | – |

Permissions are enforced in the **backend** for every request. Frontend hiding is cosmetic only.

---

## 3. Multi-tenancy requirements

| ID | Requirement | Priority |
|---|---|---|
| TEN-01 | Every tenant-owned row carries `organization_id`. | P0 |
| TEN-02 | The tenant is derived from the authenticated token on the server, never from a client-supplied header or body field. | P0 |
| TEN-03 | Every repository query is scoped by tenant automatically. A developer cannot forget the filter. | P0 |
| TEN-04 | PostgreSQL Row-Level Security is a second layer of defense on all tenant tables. | P0 |
| TEN-05 | Object storage keys are prefixed per tenant, and signed URLs are issued only after an authorization check. | P0 |
| TEN-06 | Settings, QA templates, retention policies and limits are configurable per organization. | P0 |
| TEN-07 | Usage (minutes, AI tokens, storage, seats) is tracked per tenant. | P0 |
| TEN-08 | An automated test suite proves that tenant A cannot read or change tenant B's data through any endpoint. | P0 |
| TEN-09 | Suspending an organization blocks its logins and processing immediately and keeps its data. | P0 |
| TEN-10 | Per-tenant resource limits: concurrent jobs and API rate. | P1 |
| TEN-11 | Dedicated database or region per enterprise tenant. | P2 |

---

## 4. Functional requirements by module

### 4.1 Module 1: Authentication and authorization

| ID | Requirement | Priority |
|---|---|---|
| AUTH-01 | Self-service organization registration that creates the organization and its first Org Admin, starting a free trial. | P0 |
| AUTH-02 | Email and password login; passwords hashed with Argon2id. | P0 |
| AUTH-03 | Short-lived JWT access token (15 min) and a long-lived refresh token (opaque, stored hashed). | P0 |
| AUTH-04 | Refresh-token rotation with reuse detection. Reusing an old token revokes the whole token family. | P0 |
| AUTH-05 | Logout revokes the current session; "log out all sessions" is also available. | P0 |
| AUTH-06 | Forgot and reset password with a single-use, time-limited token that is stored hashed. | P0 |
| AUTH-07 | RBAC with roles and permissions held in the database and checked by API dependencies. | P0 |
| AUTH-08 | Rate limiting on login, registration and reset (per IP and per account). | P0 |
| AUTH-09 | Account lockout or progressive delay after repeated failed logins. | P0 |
| AUTH-10 | Users can see and revoke their active sessions. | P1 |
| AUTH-11 | Email verification on registration. | P1 |
| AUTH-12 | MFA (TOTP) and SSO (SAML/OIDC) for enterprise customers. | P2 |

### 4.2 Module 2: Organization management

| ID | Requirement | Priority |
|---|---|---|
| ORG-01 | Organization profile: name, industry, country, timezone, default language, logo. | P0 |
| ORG-02 | Organization settings: retention days, allowed languages, upload permissions, notification preferences. | P0 |
| ORG-03 | Branches (locations) with CRUD; employees and teams can belong to a branch. | P0 |
| ORG-04 | Status lifecycle: `trial → active → past_due → suspended → cancelled`. | P0 |
| ORG-05 | Usage limits come from the subscription plan and are enforced at upload and processing time. | P0 |
| ORG-06 | Super Admin can list, search, suspend and reactivate organizations. | P0 |

### 4.3 Module 3: Employee and agent management

| ID | Requirement | Priority |
|---|---|---|
| EMP-01 | Create employees with a role, an employee code (unique per org), email, phone, branch and team. | P0 |
| EMP-02 | Agent profile: languages spoken, hire date, supervisor, active or inactive status. | P0 |
| EMP-03 | Invite flow: the employee gets an email to set a password. | P0 |
| EMP-04 | Deactivate (soft) rather than delete; history is kept. | P0 |
| EMP-05 | Search, filter (role, team, branch, status) and paginate. | P0 |
| EMP-06 | Bulk import from CSV with a per-row validation report. | P1 |
| EMP-07 | Seat limit enforced by the plan. | P0 |

### 4.4 Module 4: Team management

| ID | Requirement | Priority |
|---|---|---|
| TEAM-01 | Create, update and archive teams. | P0 |
| TEAM-02 | Assign agents (an agent belongs to one primary team) and supervisors (a supervisor can have many teams). | P0 |
| TEAM-03 | Team-level performance: calls, average QA, sentiment, escalations. | P0 |
| TEAM-04 | Team reports (see Module 10). | P1 |

### 4.5 Module 5: Call recording management

| ID | Requirement | Priority |
|---|---|---|
| REC-01 | Upload audio (WAV, MP3, M4A, OGG/Opus, FLAC, WebM) with size and duration validated against plan limits. | P0 |
| REC-02 | Large files upload **directly to object storage** through presigned (multipart) URLs; the API never buffers audio. | P0 |
| REC-03 | Server-side content validation (magic bytes and an ffprobe probe), not just the file extension. | P0 |
| REC-04 | Metadata: agent, customer reference (pseudonymous), direction (inbound or outbound), call start time, duration, channel layout, language hint, tags. | P0 |
| REC-05 | Call status lifecycle: `uploaded → queued → transcribing → analyzing → evaluating → completed` or `failed`. | P0 |
| REC-06 | Recordings are stored privately; playback uses short-lived (≤5 min) signed URLs after an authorization check, and every access is audited. | P0 |
| REC-07 | Retention policy per org: automatic deletion of audio after N days, with optional separate retention for transcripts. | P0 |
| REC-08 | Recording consent flag and source attestation (who confirmed the call was recorded lawfully). | P0 |
| REC-09 | Provider-independent telephony ingestion: API-key-authenticated ingestion API plus signed (HMAC) webhooks. | P1 |
| REC-10 | Duplicate detection by content hash, giving idempotent uploads. | P0 |
| REC-11 | Bulk upload with a CSV metadata manifest. | P1 |

### 4.6 Module 6: AI transcription

| ID | Requirement | Priority |
|---|---|---|
| STT-01 | Audio normalization with ffmpeg (16 kHz mono PCM for STT, stereo channels preserved if present). | P0 |
| STT-02 | Configurable STT provider behind an interface (cloud API, or local faster-whisper). | P0 |
| STT-03 | Language detection, prioritizing English, Hindi and Telugu, including code-mixed speech (e.g. Hinglish). | P0 |
| STT-04 | Timestamped segments (start, end, text, confidence). | P0 |
| STT-05 | Speaker separation: use the stereo channel split when available (agent and customer on separate channels); otherwise diarization. | P0 |
| STT-06 | Agent/customer role labeling (channel mapping, else heuristic plus LLM labeling, with a confidence score). | P0 |
| STT-07 | Retries with exponential backoff; failures are recorded with a reason; reprocessing is manual. | P0 |
| STT-08 | Optional PII redaction (phone, card and Aadhaar-like numbers) in stored transcripts. | P1 |
| STT-09 | Custom vocabulary or keyword boosting per organization. | P2 |

### 4.7 Module 7: AI conversation intelligence

All AI outputs are **structured JSON validated against Pydantic schemas**. Invalid output is retried once with a repair prompt and then marked failed. Results are labeled in the UI as AI-generated assessments, not verified facts.

| ID | Output | Priority |
|---|---|---|
| AI-01 | Summary (short and detailed) | P0 |
| AI-02 | Customer intent (organization-configurable taxonomy plus "other") | P0 |
| AI-03 | Customer sentiment (overall and trajectory: start, end) with a score in −1..1 | P0 |
| AI-04 | Agent tone and sentiment | P1 |
| AI-05 | Keywords and organization-defined tracked phrases | P0 |
| AI-06 | Objections and complaints, each with a transcript segment reference | P0 |
| AI-07 | Resolution status (`resolved`, `unresolved`, `partially_resolved`, `unknown`) | P0 |
| AI-08 | Follow-up required, with action items | P0 |
| AI-09 | Escalation detected (requested or occurred) with evidence | P0 |
| AI-10 | Highlights (key moments with timestamps) | P1 |
| AI-11 | Every claim that cites evidence references real segment IDs; the server checks that the cited segment exists and that quoted text appears in it. | P0 |
| AI-12 | Prompt templates are versioned; every result stores provider, model, prompt version, token usage and cost. | P0 |

### 4.8 Module 8: Automated quality assurance

| ID | Requirement | Priority |
|---|---|---|
| QA-01 | Org Admins create evaluation templates with criteria, weights (points) and descriptions. | P0 |
| QA-02 | Criteria types: scored (0..max points), yes/no, N/A allowed. | P0 |
| QA-03 | Mandatory (critical) criteria: failing one can cap or zero the total score, as configured. | P0 |
| QA-04 | Templates are versioned. An evaluation always records the template version it used, and editing a template never changes past scores. | P0 |
| QA-05 | AI scores each criterion with an explanation and transcript evidence (segment IDs and quotes) that is validated as in AI-11. | P0 |
| QA-06 | If no evidence exists, the AI must return "insufficient evidence" or N/A rather than inventing it. | P0 |
| QA-07 | Compliance criteria are labeled as "adherence indicators". The system never declares legal or regulatory compliance. | P0 |
| QA-08 | Supervisors review, override per-criterion scores with a mandatory reason, and finalize. | P0 |
| QA-09 | Full history: AI-original score, every correction (who, when, why) and the final score. | P0 |
| QA-10 | Templates can be assigned per team or call type; the organization has a default. | P1 |
| QA-11 | AI-versus-human agreement metrics (calibration report). | P1 |
| QA-12 | Agents can see finalized evaluations and acknowledge or dispute them. | P1 |

### 4.9 Module 9: Analytics dashboard

| ID | Metric or feature | Priority |
|---|---|---|
| ANA-01 | Totals: calls, processed, failed, in progress | P0 |
| ANA-02 | Average call duration, total minutes | P0 |
| ANA-03 | Average QA score and its trend over time | P0 |
| ANA-04 | Agent leaderboard and per-agent drill-down | P0 |
| ANA-05 | Team comparison | P0 |
| ANA-06 | Sentiment distribution and trend | P0 |
| ANA-07 | Top complaints, intents and objections | P0 |
| ANA-08 | Escalation trend | P0 |
| ANA-09 | Processing usage versus plan limits | P0 |
| ANA-10 | Filters: date range, team, agent, branch, direction, language. Super Admin can also filter by organization. | P0 |
| ANA-11 | Scope follows role: an agent sees only themselves; a supervisor sees only their teams. | P0 |

### 4.10 Module 10: Reports

| ID | Report | Priority |
|---|---|---|
| RPT-01 | Agent performance report | P0 |
| RPT-02 | Team report | P0 |
| RPT-03 | Call-level report (one call: summary, transcript, evaluation) | P0 |
| RPT-04 | Quality report (by criterion) | P0 |
| RPT-05 | Sentiment report | P1 |
| RPT-06 | Compliance-adherence report | P1 |
| RPT-07 | CSV export (streamed) | P0 |
| RPT-08 | PDF export (generated in the background; download through a signed URL) | P1 |
| RPT-09 | Scheduled reports by email | P2 |

### 4.11 Module 11: Subscription and billing

| ID | Requirement | Priority |
|---|---|---|
| BIL-01 | Plans: Free Trial, Starter, Growth, Enterprise, with limits on seats, monthly processed minutes, storage, retention and features. | P0 |
| BIL-02 | Plan limits enforced in code (upload, processing, seat creation). | P0 |
| BIL-03 | Usage records per event (minutes transcribed, LLM tokens, storage bytes), with monthly aggregation. | P0 |
| BIL-04 | Subscription status and billing-period tracking. | P0 |
| BIL-05 | Payment-gateway abstraction (Razorpay or Stripe adapter). **Disabled unless real credentials are configured.** With no gateway, the UI shows "manual invoicing" and makes no claim that a payment succeeded. | P1 |
| BIL-06 | Payment history from verified gateway webhooks only (signature checked). | P1 |
| BIL-07 | GST-compliant invoices for Indian customers. | P2 |

### 4.12 Module 12: Notifications

| ID | Requirement | Priority |
|---|---|---|
| NOT-01 | In-app notifications with a read/unread state. | P0 |
| NOT-02 | Email via a configurable SMTP or provider adapter; logged to the console in development. | P0 |
| NOT-03 | Events: processing completed, processing failed, low QA score (configurable threshold), escalation detected, plan limit at 80% and 100%, trial ending. | P0 |
| NOT-04 | Per-user notification preferences. | P1 |
| NOT-05 | Live dashboard updates (SSE or polling). | P1 |

### 4.13 Platform (Super Admin)

| ID | Requirement | Priority |
|---|---|---|
| PLT-01 | Organization list with status, plan, usage and last activity | P0 |
| PLT-02 | Processing failure monitor: failed jobs, error class, retry action | P0 |
| PLT-03 | Plan catalog management | P1 |
| PLT-04 | Platform settings (default providers, global limits, feature flags) | P1 |
| PLT-05 | Impersonation or "break-glass" access to tenant data: reason required, time-boxed, audited | P2 |

---

## 5. AI processing pipeline requirements

```
Upload complete → validate → normalize → STT → diarize / label roles
   → language detection → LLM analysis → QA evaluation
   → validate structured outputs → persist → usage & cost record → notify
```

| ID | Requirement | Priority |
|---|---|---|
| PIPE-01 | Runs fully asynchronously in Celery workers; no audio processing in HTTP requests. | P0 |
| PIPE-02 | Each stage is idempotent and resumable: a retry skips stages that already completed. | P0 |
| PIPE-03 | Job and stage status, attempts, error and duration are persisted and visible in the UI. | P0 |
| PIPE-04 | Retries with exponential backoff and jitter for transient errors; no retry for permanent errors (bad audio, invalid file). | P0 |
| PIPE-05 | Separate queues (`stt`, `llm`, `default`) with configurable concurrency. | P0 |
| PIPE-06 | Cost tracking per call (STT seconds, LLM tokens, estimated cost). | P0 |
| PIPE-07 | Per-tenant limit on concurrent jobs so one tenant cannot starve the others. | P1 |
| PIPE-08 | Dead-letter handling: after the final failure, Super Admin and Org Admin are notified. | P0 |
| PIPE-09 | Deterministic mock providers for tests and offline development. | P0 |

---

## 6. Non-functional requirements

### 6.1 Security

| ID | Requirement | Priority |
|---|---|---|
| SEC-01 | TLS everywhere outside localhost; HSTS in production. | P0 |
| SEC-02 | Secrets only from environment or a secret manager; none in the repo. `.env.example` lists every variable. | P0 |
| SEC-03 | Input validation on every endpoint (Pydantic); ORM-parameterized queries only. | P0 |
| SEC-04 | CORS allow-list per environment. | P0 |
| SEC-05 | Secure error handling: no stack traces or internal details in responses; correlation ID instead. | P0 |
| SEC-06 | Audit log for authentication events, permission changes, recording access, evaluation corrections, exports, settings changes and deletions. Append-only. | P0 |
| SEC-07 | Object storage is private, encrypted at rest (SSE), and serves files only through signed URLs. | P0 |
| SEC-08 | Security headers (CSP, X-Content-Type-Options, frame-ancestors). | P0 |
| SEC-09 | Dependency vulnerability scanning in CI (pip-audit, npm audit). | P1 |
| SEC-10 | Field-level encryption for especially sensitive columns (e.g. customer phone numbers). | P1 |

### 6.2 Privacy and compliance (India first)

- Designed to support obligations under India's **Digital Personal Data Protection Act, 2023** and its rules. The customer organization is the Data Fiduciary and CallMind acts as its Data Processor. Contracts (a DPA) define the responsibilities.
- Configurable retention and deletion. Deletion removes the audio from storage and is audited.
- Consent and recording authorization are captured per recording or per integration (REC-08).
- Data minimization: customer identifiers are stored as pseudonymous references, with optional PII redaction.
- Data residency: the default deployment region is India (e.g. AWS `ap-south-1` or GCP `asia-south1`). When AI providers process data outside India, the organization's settings must disclose it.
- Sector rules (RBI for banking, health-data norms for hospitals) are the customer's responsibility. CallMind provides the tools (retention, access control, audit) but does **not** certify compliance.
- Legal review of the DPA, privacy policy and terms is required before the commercial launch. This is a non-engineering dependency.

### 6.3 Performance and scalability (MVP targets, to be verified by load tests)

| Metric | MVP target |
|---|---|
| API p95 latency (non-report read endpoints) | < 300 ms at 50 concurrent users |
| Dashboard aggregate query p95 | < 1 s for an org with 100k calls |
| Upload | Direct to storage; up to 500 MB per file (configurable) |
| Throughput (one worker host) | Limited by the STT provider; target 500 or more call-hours a day with cloud STT |
| Availability (pilot) | 99.5% monthly |

The architecture scales horizontally (stateless API, more workers, read replicas). **The MVP does not claim to support millions of users.** Capacity is stated only after it has been measured.

### 6.4 Reliability and operations

- Health endpoints: `/health/live` and `/health/ready` (checks the database, Redis and storage).
- Structured JSON logs with request ID, tenant ID and user ID (never content or PII).
- Prometheus metrics (requests, latency, queue depth, job outcomes, AI cost); Grafana dashboards (P1).
- Daily automated Postgres backups, point-in-time recovery in production, and a documented and tested restore.
- Database migrations only through Alembic, applied in CI and deployment.

### 6.5 Integrations

- Generic telephony ingestion: `POST /api/v1/integrations/{id}/recordings` with an organization API key and an HMAC signature, or a fetch-from-URL job. Provider-specific adapters plug in behind the interface.
- Outbound webhooks to notify customers when processing completes (P1).

### 6.6 Accessibility and UX

- WCAG 2.1 AA target: keyboard navigation, labels, contrast, focus states.
- Responsive from 360 px mobile to wide desktop.
- Every data view has loading, empty and error states. No button without a working action.

### 6.7 Quality

- Backend test coverage of at least 80% on services and repositories; 100% of endpoints covered by authorization tests.
- CI blocks a merge on failing tests, lint (ruff), type checks (mypy) or frontend lint, type check and tests.
- End-to-end test (Playwright) for the golden path in §8.

---

## 7. Data that the platform stores

| Data | Sensitivity | Storage | Default retention |
|---|---|---|---|
| Audio recordings | High (voice, PII) | Object storage, private, SSE | Org-configurable (default 90 days) |
| Transcripts | High | PostgreSQL | Org-configurable (default 365 days) |
| AI insights and evaluations | Medium | PostgreSQL | Life of the account |
| User accounts | Medium | PostgreSQL | Life of the account |
| Audit logs | Medium | PostgreSQL (append-only) | At least 1 year |
| Usage and billing records | Low–Medium | PostgreSQL | 8 years (tax) |

---

## 8. Acceptance: golden-path scenario (end-to-end test)

1. A visitor registers organization "Acme BPO" and becomes its Org Admin (trial plan).
2. The Org Admin logs in and creates a branch, a team, a supervisor and two agents.
3. The Org Admin creates a QA template (Greeting 10, Communication 20, Resolution 30, Compliance 20 with the mandatory flag, Customer Handling 20).
4. The Supervisor uploads a recording for Agent 1.
5. The pipeline runs: the transcript appears with speaker labels and timestamps; summary, sentiment, intent and evaluation appear with evidence.
6. The Supervisor corrects one criterion with a reason; the history shows both scores.
7. The dashboard shows 1 processed call, the average QA score and the sentiment distribution.
8. The Org Admin exports the agent report as CSV.
9. Agent 1 logs in and sees only their own call; Agent 2 sees none.
10. An admin of a second organization, "Beta Hospital", cannot see any of Acme's data through any endpoint (tested directly against the API).

---

## 9. Assumptions and open decisions

| # | Decision | Default assumed | Needs confirmation? |
|---|---|---|---|
| D1 | LLM provider | Provider abstraction. The default adapter is Anthropic Claude; an OpenAI-compatible adapter is also available. A mock adapter is used in tests. | Yes: which provider and API key you have |
| D2 | STT provider | Cloud STT adapter (e.g. Deepgram, Google STT, OpenAI Whisper API, or Sarvam AI for Indic languages) plus local `faster-whisper` (small model) for offline development | Yes: provider and key; Telugu accuracy must be benchmarked |
| D3 | Cloud | AWS (`ap-south-1`) with S3 and RDS. Local development uses MinIO. GCP is supported through a storage adapter. | Yes |
| D4 | Payment gateway | Razorpay adapter (India), disabled until credentials are provided | Later |
| D5 | Email provider | SMTP adapter (e.g. AWS SES); console in development | Later |
| D6 | Diarization | Stereo channel split first; cloud provider diarization; `pyannote` optional (needs a GPU in practice) | No |
| D7 | Customer phone numbers | Stored hashed or pseudonymized unless the org enables raw storage | No |

The development machine (3 CPUs, 3.3 GB RAM, no GPU) cannot run large Whisper models at a useful speed. Local development therefore uses the mock STT and a small faster-whisper model; real accuracy testing uses a cloud STT provider.
