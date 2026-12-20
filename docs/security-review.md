# Security review (Phase 11, 20 Dec 2026)

Scope: the API, worker and web app as built through Phase 10, checked against the security requirements in [MASTER_REQUIREMENTS.md](../MASTER_REQUIREMENTS.md) (SEC-01 to SEC-10) and the multi-tenancy rules. "Test" names the automated check that guards each item.

## Requirements

| ID | Requirement | Status | How it is met / test |
|---|---|---|---|
| SEC-01 | TLS outside localhost; HSTS in production | Partly (Phase 12) | HSTS header is sent when `ENVIRONMENT=production` (`security_headers.py`). TLS termination is set up with the production deployment in Phase 12 |
| SEC-02 | Secrets only from the environment; none in the repo | Met | Settings come from the environment; `.env` is git-ignored; `.env.example` lists every variable. A scan of the repository for key patterns (cloud keys, private keys, model API tokens) found nothing. AI keys are read from `AI_KEY_*` variables and never returned by the API |
| SEC-03 | Input validation on every endpoint; parameterized queries | Met | Pydantic schemas with `extra="forbid"` on request bodies; SQLAlchemy only (raw SQL uses bound parameters; JSON paths are constants). Test: `test_route_security_sweep.py` sends junk bodies to every route as every role: no 500s |
| SEC-04 | CORS allow-list per environment | Met | `CORS_ORIGINS`; a `*` origin is refused at start-up in production |
| SEC-05 | No stack traces or internals in responses | Met | Every error is the `{"error": {code, message, request_id}}` envelope; unhandled errors are logged with the request id and answered with a generic 500. The sweep above found no 500 |
| SEC-06 | Audit log (auth, permissions, recording access, corrections, exports, settings, deletions); append-only | Met | `audit_logs`, written by the services; exports (`report.exported`), plan changes and platform retries were added this release. QA correction history and usage records are append-only for the application role |
| SEC-07 | Private object storage, encrypted at rest, signed URLs only | Partly (Phase 12) | Buckets are private; uploads and playback use short-lived signed URLs (playback audited). Encryption at rest (S3 SSE-KMS) is configured with the production storage in Phase 12; the local SeaweedFS has none |
| SEC-08 | Security headers | Met | CSP `default-src 'none'; frame-ancestors 'none'` on the API, `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Permissions-Policy` |
| SEC-09 | Dependency vulnerability scanning | Met | `make audit` runs `pip-audit` and `npm audit`. Run on 20 Dec 2026: **no known vulnerabilities** (Python: pinned requirements and the installed environment; npm: 0). Added to CI in Phase 12 |
| SEC-10 | Field-level encryption of sensitive columns | Not built (P1) | Customer phone numbers aren't stored as separate fields today; transcript redaction (STT-08) is still pending |

## Access control

| Check | Status / test |
|---|---|
| Every route except the five sign-in endpoints and the health checks needs a token | `test_every_other_route_needs_a_token` (all routes from the OpenAPI schema; logout is refused by its CSRF check) and `test_the_public_list_is_exact` |
| Tenant isolation | Row-level security (ENABLE + FORCE) on every tenant table, checked by `test_rls_coverage`; the application role can't bypass it. `test_api_isolation.py` tries every ID route with another organization's ids and expects the same 404 as a missing id; platform routes refuse tenants |
| Role scope | Supervisors see their teams, agents their own calls (dashboards, reports, calls, evaluations). Platform admins see aggregates only (no per-agent data or tenant reports) |
| Rate limits | Sign-in endpoints (per IP and per account), **every signed-in request: 600 a minute per user and 3,000 per organization**, CSV exports 20 a minute, upload starts 60 a minute. Answers 429 with `Retry-After`. Test: `test_api_rate_limits.py` |
| Sessions | Short-lived access tokens; rotating refresh tokens with reuse detection; suspension revokes every session |

## Fixed in this phase

- General API rate limiting (was: sign-in endpoints only).
- Two uploads started at the same moment could both fit into the last free storage. Upload starts are now serialized per organization (a transaction lock); `test_uploads_started_together_cannot_overfill_storage` starts four at once with room for one and expects exactly one to be accepted (and fails without the lock).

## Open items

| Item | When |
|---|---|
| TLS, HSTS on the public domain, S3 encryption at rest, secret manager | Phase 12 (deployment) |
| Dependency scans and the test suite in CI | Phase 12 |
| Field-level encryption; transcript redaction of phone, card and Aadhaar numbers | P1 (after launch decisions) |
| Two-factor login, email verification at sign-up | P1 |
| External penetration test | Before launch |
