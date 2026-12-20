# CallMind AI — API reference

Base path: `/api/v1`. Interactive OpenAPI docs are served at `/api/docs` outside production.
This page covers the endpoints that exist today (Phases 3–7). Each later phase adds its own section.

## Conventions

- **Format.** JSON in and out. Request bodies reject unknown fields (`422`).
- **Authentication.** `Authorization: Bearer <access token>`. Access tokens are JWTs (HS256) that
  live 15 minutes. The refresh token is never in a response body: it is an `httpOnly`,
  `SameSite=Strict` cookie scoped to `/api/v1/auth` (and `Secure` outside development).
- **CSRF.** Endpoints that act on the refresh cookie (`/auth/refresh`, `/auth/logout`) require the
  header `X-CallMind-CSRF: 1`. A cross-site form cannot set custom headers.
- **Errors.** Every error has one shape, and `request_id` matches the server logs:
  ```json
  { "error": { "code": "seat_limit_reached", "message": "…", "request_id": "…", "details": [] } }
  ```
  `422` responses list validation problems in `details` as `{loc, msg, type}`.
- **Pagination.** `?page=1&page_size=25` (max 100). Responses are `{items, total, page, page_size}`.
- **Tenant isolation.** A record in another organization, or outside your data scope, gives the
  same `404` as a record that doesn't exist.
- **Rate limits.** `429 rate_limited` responses carry `Retry-After` (seconds). Sign-in endpoints are limited per IP and per account; every signed-in request to 600 a minute per user and 3,000 a minute per organization; CSV report downloads to 20 a minute and upload starts to 60 a minute per user.

| Limit | Allowance |
|---|---|
| Login per IP | 20 / minute |
| Login per account | 5 / minute |
| Registration per IP | 5 / hour |
| Forgot password per IP | 5 / 15 minutes |
| Forgot password per account | 3 / 15 minutes |
| Refresh per IP | 60 / minute |

After 5 consecutive wrong passwords, an account is locked for 15 minutes.

## Roles, permissions and data scope

| Role | Data scope | Employee management |
|---|---|---|
| `platform_admin` | Platform | No. Manages organizations under `/platform` and gets `403` on tenant screens |
| `org_admin` | Whole organization | Read and manage |
| `supervisor` | Agents of the active teams they supervise, plus themselves | Read |
| `agent` | Own records | None |

A supervisor's team scope is recomputed on every request, so moving an agent between teams takes
effect at once.

`GET /me` returns the caller's exact `permissions` list. The frontend uses it only to hide
controls; the API enforces every permission itself.

## Authentication — `/auth`

| Method and path | Auth | Body | Success | Notable errors |
|---|---|---|---|---|
| `POST /auth/register` | — | `organization_name, industry?, country?, timezone?, full_name, email, password, accept_terms: true` | `201` tokens and cookie. Creates the organization (trial plan) and its first admin. | `409 email_taken`, `422`, `429` |
| `POST /auth/login` | — | `email, password` | `200` tokens and cookie | `401 invalid_credentials` (same for unknown email, wrong password, locked or inactive account), `403 organization_suspended`, `429` |
| `POST /auth/refresh` | cookie + CSRF | — | `200` new tokens; the cookie is **rotated** | `401 session_*`, `403 csrf_failed` |
| `POST /auth/logout` | cookie + CSRF | — | `204`, cookie cleared (idempotent) | `403 csrf_failed` |
| `POST /auth/logout-all` | bearer | — | `204`; every session of the account is revoked | `401` |
| `POST /auth/password/forgot` | — | `email` | `202` **always**, so accounts can't be discovered. A reset link is emailed if the account exists. | `429` |
| `POST /auth/password/reset` | — | `token, new_password` | `204`. Also accepts **invitation** tokens; that activates the invited account. All sessions are revoked. | `400 invalid_token` (unknown, used or expired), `422` |

Token response: `{"access_token": "…", "token_type": "bearer", "expires_in": 900}`.

**Refresh rotation and reuse detection.** Every refresh issues a new refresh token and retires the
old one. If a retired token is presented again (meaning someone kept a copy), the whole session
family is revoked and the user must sign in again.

**Password policy.** 10–128 characters, not a common password, at least 4 distinct characters,
and must not contain the email's local part.

## Current user — `/me`

| Method and path | Body | Success | Notes |
|---|---|---|---|
| `GET /me` | — | Profile, roles, permissions, `data_scope`, organization and subscription summary | |
| `PATCH /me` | `full_name?, phone?` | Updated profile | An empty `phone` removes it |
| `POST /me/password` | `current_password, new_password` | `204` | Other sessions are revoked; this one stays signed in |
| `GET /me/sessions` | — | Active sessions; `current: true` marks this one | |
| `DELETE /me/sessions/{session_id}` | — | `204` | `404` for sessions that aren't yours |

## Employees — `/users`

Reading needs `users:read`; everything else needs `users:manage`.

| Method and path | Body / query | Success | Notable errors |
|---|---|---|---|
| `GET /users` | `q` (name, email or employee code), `status` (`invited`, `active`, `disabled`), `role`, `branch_id`, `team_id`, `page`, `page_size` | Page of users, limited to the caller's data scope | `403` |
| `POST /users` | `email, full_name, role (org_admin, supervisor, agent), employee_code?, phone?, branch_id?, team_id?, languages?, hire_date?` | `201` invited user. An invitation email with a one-time link is sent. | `409 seat_limit_reached`, `409 email_taken`, `409 employee_code_taken`, `422 invalid_branch`, `422 invalid_team`, `422 team_requires_agent` |
| `GET /users/{id}` | — | User | `404` |
| `PATCH /users/{id}` | `full_name?, phone?, employee_code?, branch_id?, team_id?, languages?, hire_date?` | User. `team_id` moves an agent; `null` removes them from their team. | `409`, `422 invalid_branch`, `422 invalid_team`, `422 team_requires_agent` |
| `PUT /users/{id}/roles` | `roles: [...]` | User. Removing `agent` takes them out of their team; removing every supervising role ends their supervisor memberships. | `409 cannot_change_own_roles`, `409 last_admin` |
| `POST /users/{id}/deactivate` | — | User (`disabled`); their sessions are revoked at once | `409 cannot_deactivate_self`, `409 last_admin` |
| `POST /users/{id}/reactivate` | — | User | `409 seat_limit_reached` |
| `POST /users/{id}/resend-invite` | — | `204`; previous invitation links stop working | `409 not_invited` |

Seats count every user who isn't deactivated, invited users included. The limit comes from the
organization's plan (trial: 5).

Users carry `team` (`{id, name}` or `null`), `languages` (codes such as `en`, `hi`, `te`; at most 20)
and `hire_date`. An agent belongs to at most one team at a time.

An organization always keeps at least one active admin. The check is serialized per organization,
so two admins demoting each other at the same moment cannot both succeed.

## Organization — `/organization`

| Method and path | Permission | Body | Success | Notable errors |
|---|---|---|---|---|
| `GET /organization` | `organization:read` | — | Organization profile, settings and `max_retention_days` from the plan | |
| `PATCH /organization` | `organization:update` | Any of `name, industry, country, timezone (IANA), default_language, retention_days_audio, retention_days_transcript, settings` | Organization | `422 retention_exceeds_plan` (`details.max_retention_days`), `422 default_language_not_allowed` |
| `GET /organization/logo-url` | `organization:read` | — | `{url, expires_at, updated_at}`: a signed URL valid for 1 hour, or `url: null` | |
| `PUT /organization/logo` | `organization:update` | The image as the raw body, with `Content-Type: image/png`, `image/jpeg` or `image/webp` (max 1 MB) | `{url, …}` | `413 file_too_large`, `422 unsupported_image` (SVG is refused), `422 image_type_mismatch` |
| `DELETE /organization/logo` | `organization:update` | — | `204` | |

`settings` also holds `stereo_agent_channel` (`left`/`right`), `intent_taxonomy` (1–30 slugs such as `billing`; `other` is always added) and `tracked_phrases` (up to 50, 2–80 characters each).

`settings` is merged into the stored value, so a PATCH may send only the keys it changes:

```json
{
  "allowed_languages": ["en", "hi", "te"],
  "agents_can_upload": false,
  "notifications": { "evaluation_ready": true, "processing_failed": true, "weekly_summary": false,
                     "low_score": true, "escalation": true },
  "low_score_threshold": 60
}
```

The `notifications` switches decide which in-app notifications are also emailed (see Notifications). `weekly_summary` is stored but no summary email is sent yet. `low_score_threshold` (0–100) is the QA percentage below which supervisors and admins are alerted.

The logo's content is checked against its type before it is stored. The response also carries
`has_logo` and `logo_updated_at`.

The default language must be one of `allowed_languages`. Every change is written to the audit log
with the list of fields changed. `agents_can_upload` gives agents `calls:upload` for their own calls.
`retention_days_audio` is applied hourly by the retention job. Not in effect yet: notification
emails (Module 12), and transcript retention (transcripts arrive in Phase 6).

## Branches — `/branches`

Reading needs `branches:read` (admins and supervisors); changes need `branches:manage` (admins).

| Method and path | Body / query | Success | Notable errors |
|---|---|---|---|
| `GET /branches` | `q` (name, code or city), `page`, `page_size` | Page of branches with `employee_count` and `team_count` | |
| `POST /branches` | `name, code (letters, digits, . _ -; max 32), address?, city?, phone?, timezone?` | `201` branch | `409 branch_code_taken` |
| `GET /branches/{id}` | — | Branch | `404` |
| `PATCH /branches/{id}` | any of the create fields | Branch | `409 branch_code_taken` |
| `DELETE /branches/{id}` | — | `204` (soft delete) | `409 branch_in_use` (`details`: employees, teams) |

## Teams — `/teams`

Reading needs `teams:read`; changes need `teams:manage` (admins). Supervisors see only the teams
they supervise.

| Method and path | Body / query | Success | Notable errors |
|---|---|---|---|
| `GET /teams` | `q`, `status` (`active` default, `archived`, `all`), `branch_id`, `page`, `page_size` | Page of teams with `agent_count` and `supervisors` | |
| `POST /teams` | `name, description?, branch_id?` | `201` team detail (adds `agents`) | `409 team_name_taken`, `422 invalid_branch` |
| `GET /teams/{id}` | — | Team detail | `404` |
| `PATCH /teams/{id}` | any of the create fields | Team detail (archived teams can be edited too) | `409 team_name_taken`, `422 invalid_branch` |
| `POST /teams/{id}/archive` | — | Team detail. Supervisor memberships are ended. | `409 team_not_empty` |
| `POST /teams/{id}/unarchive` | — | Team detail | `409 team_name_taken` |
| `POST /teams/{id}/members` | `user_id, role (agent, supervisor)` | Team detail. An agent already in another team is **moved**. Repeating the same request is a no-op. | `409 team_archived`, `409 already_member`, `422 invalid_user`, `422 member_role_mismatch`, `409 concurrent_update` |
| `DELETE /teams/{id}/members/{user_id}` | — | Team detail | `404` when not a member |

Team names are unique among active teams, case-insensitively. Only users with the `agent` role can
be agents; supervisors must hold `supervisor` or `org_admin`.

## Calls and recordings — `/calls`

Reading needs `calls:read`; uploading `calls:upload` (admins, supervisors, and agents when the
organization allows it); playback `recordings:play`; deletion `calls:delete` (admins).
Admins see every call, supervisors the calls of the agents in the teams they supervise (and
calls recorded for those teams), agents their own. Other calls are `404`.

**Upload flow.** The audio never passes through the API:

1. `POST /calls/uploads` checks everything that can be checked before the file is sent, creates
   the call (`uploading`) and returns signed URLs.
2. The browser `PUT`s the file straight to storage: one request, or one per part for files over
   64 MB. A single PUT must carry exactly the returned `content_type`.
3. `POST /calls/{id}/upload/complete` checks the stored size and the file's signature, then
   queues validation (`uploaded`).
4. A worker copies the file to its final location, runs **ffprobe**, hashes it and checks the
   plan's minutes. The call becomes `queued` (waiting for transcription) or `failed` with a
   reason.
5. If a transcription model is selected (see AI settings below), a transcription job follows:
   `transcribing`, then `transcribed`, or `failed` with a reason. With no model selected, calls
   stay `queued` and are transcribed automatically once one is chosen.
6. If an analysis model is selected, an AI analysis job follows: `analyzing`, then `analyzed`.
   A failed analysis never marks the call `failed`: it stays `transcribed` with
   `failure_code`/`failure_message` set, and can be analysed again.

| Method and path | Body / query | Success | Notable errors |
|---|---|---|---|
| `GET /calls/upload-options` | — | Accepted extensions, plan allowances left (file size, storage, minutes), allowed languages, the consent statement and its version | `403` |
| `POST /calls/uploads` | `agent_id, file_name, content_type, size_bytes, direction (inbound, outbound), consent_confirmed: true, consent_statement_version, started_at?, customer_ref?, external_id?, language?, tags?` | `201` upload ticket: `{call_id, recording_id, method (single, multipart), content_type, url, parts[{part_number, url, size_bytes}], part_size_bytes, expires_at}` | `422 unsupported_format`, `422 content_type_mismatch`, `422 consent_outdated`, `422 language_not_allowed`, `422 invalid_agent`, `422 not_an_agent`, `422 file_too_large`, `409 storage_limit_reached`, `409 monthly_minutes_exhausted`, `409 no_subscription`, `409 external_id_taken`, `409 too_many_pending_uploads` |
| `POST /calls/{id}/upload/complete` | — | Call detail. Repeating it is harmless. Only the uploader may complete. | `409 upload_incomplete` (`details.received`, `details.expected`), `422 size_mismatch`, `422 not_audio` (the call is then `failed`), `403` |
| `POST /calls/{id}/upload/cancel` | — | `204`; the upload is discarded | `409 not_uploading`, `403` |
| `GET /calls` | `q` (agent name, customer reference, external ID), `status`, `direction`, `agent_id`, `team_id`, `date_from`, `date_to`, `page`, `page_size` | Page of calls, newest first | |
| `GET /calls/{id}` | — | Call detail: metadata, consent attestation, recording facts measured by the server (size, format, codec, channels, sample rate, duration), processing jobs, `can_play` | `404` |
| `POST /calls/{id}/recording/playback` | — | `{url, expires_at, content_type}`: a signed URL valid for at most 5 minutes. Every call is audit-logged (`recording.accessed`). `Cache-Control: no-store`. | `409 recording_unavailable` (deleted, rejected, or removed by retention) |
| `DELETE /calls/{id}` | — | `204`; the audio is deleted from storage, the metadata kept for audit | `404` |
| `GET /calls/{id}/transcript` | — | Transcript: `provider, model, profile, is_test_data, language, speaker_source (channel, provider, none), word_count, audio_seconds, segments[{idx, start_ms, end_ms, speaker (agent, customer, unknown), channel, text, confidence}]` | `404 no_transcript` |
| `GET /calls/{id}/insights` | — | The AI analysis (see below). `input_tokens`, `output_tokens` and `estimated_cost_usd` are `null` unless you are an organization admin | `404 no_insights` |
| `POST /calls/{id}/analysis/retry` | — | Call detail; analysis runs again and replaces the insight. Needs `calls:upload` | `409 analysis_not_configured`, `409 already_processing`, `409 not_analyzable` |
| `POST /calls/{id}/transcription/retry` | — | Call detail; transcription starts again, replacing the old transcript. Needs `calls:upload`. | `409 transcription_not_configured`, `409 already_processing`, `409 not_reprocessable`, `409 recording_unavailable` |

Rules:
- **Formats:** WAV, MP3, M4A, OGG/Opus, FLAC, WebM, judged by content as well as the extension.
  Video files are refused.
- **Duration:** at most `MAX_CALL_DURATION_MINUTES` (default 240).
- **Consent (REC-08):** each call records who confirmed it, when, and which version of the
  statement.
- **Customer reference:** must be pseudonymous, such as a CRM or ticket ID. Phone numbers and
  email addresses are refused.
- **Duplicates (REC-10):** the same audio already verified in the organization fails with
  `duplicate_recording` and `failure_details.existing_call_id`.

Reasons a call can fail:
- `failure_code` values: `not_audio`, `size_mismatch`, `invalid_audio`, `no_audio`,
  `contains_video`, `format_mismatch`, `invalid_duration`, `too_long`, `duplicate_recording`,
  `monthly_minutes_exceeded`, `modified_after_upload`, `upload_missing`, `processing_failed`,
  `upload_abandoned`.
- A message the user can act on is in `failure_message`.

### Transcripts

- **Speaker roles (`speaker_source`):**
  - `channel`: stereo calls are split into one channel per party, and the organization's
    `stereo_agent_channel` setting (`left` or `right`) says which is the agent. Reliable.
  - `provider`: the model separated the speakers, and the first speaker of each chunk is taken
    as the agent. An estimate.
  - `none`: the model doesn't separate speakers.
- **Chunking:** audio is converted to 16 kHz mono MP3 and split into chunks under the model's
  upload limit. Segment times are always relative to the start of the call.
- **Test data:** `is_test_data: true` marks output of the development-only test provider.
- **Retention:** transcripts are deleted after the organization's `retention_days_transcript`.

### AI insights (`GET /calls/{id}/insights`)

An **AI-generated assessment, not verified facts**. The response gives `result` plus traceability: `provider`, `model`, `profile`, `prompt_version`, `is_test_data`, `evidence_checked`, `evidence_dropped`.

`result` has these sections:

| Section | Contents |
|---|---|
| `summary` | `short`, `detailed`, `key_points[{point, segments}]`, `unverified_numbers` |
| `sentiment` | The customer's: `overall` (positive, neutral, negative, mixed), `score` (−1 to 1), `start`, `end`, `trend`, `rationale`, `evidence` |
| `intent` | `primary` (from the organization's `intent_taxonomy`, or `other` with `other_description`), `secondary`, `confidence`, `topics`, `keywords`, `evidence` |
| `outcome` | `resolution`, `follow_up_required`, `action_items[{description, owner, due, segments}]`, `escalation{kind, detected, unconfirmed_claim, reason, evidence}`, `issues[{kind: complaint or objection, description, evidence}]`, `unverified_numbers` |
| `agent` | `tone`, `empathy`, `clarity`, `strengths`, `improvements` (each with evidence), and `metrics`. The metrics are measured by code: talk share, turns, longest monologue, silences, response time, interruptions, words per minute; or `available: false` with a `reason` |
| `tracked_phrases` | For each organization phrase: `count`, `segments`, `first_at_ms`, `by_speaker`. Found by exact word matching, not by AI |
| `keywords`, `repaired`, `dropped_evidence` | `repaired` is true when the one repair attempt was needed |

Evidence items are `{segment, quote, speaker, start_ms}`, and **every one has been verified**. A quote must really appear in that transcript line (case, spacing, punctuation and Unicode form are ignored; small typos are tolerated; added, missing or changed words are not). Each section also has a speaker rule:

| Evidence for | Must come from |
|---|---|
| Sentiment, intent, complaints and objections | Customer lines |
| Agent feedback | Agent lines |
| Escalation | Either speaker |

Evidence that fails is listed in `dropped_evidence` with its reason. A complaint, objection or agent observation left without evidence is removed. An escalation without evidence isn't counted as `detected`.

### Analysis failure codes (on the call while it stays `transcribed`)

| Code | Effect |
|---|---|
| `analysis_not_configured`, `analysis_config_error` | Waits; picked up automatically once the setting or key is fixed |
| `analysis_invalid_output` | The answer was still unusable after one repair attempt; analyse again |
| `transcript_too_long` | The transcript doesn't fit the model's context window; choose a larger model |
| `analysis_failed` | Refused, or failed after retries; analyse again |

Timeouts, rate limits and outages are retried with backoff.

### Transcription failure codes

| Code | Effect on the call |
|---|---|
| `transcription_not_configured` (no model selected), `transcription_config_error` (missing or rejected key, unknown model) | Returns to `queued` and is picked up again automatically |
| `transcription_failed`, `audio_unreadable` | Fails; the recording is kept and can be reprocessed |

Timeouts, rate limits and provider outages are retried with backoff.

## QA scorecards and evaluations (Phase 8)

### Scorecards — `/qa/templates`

`qa_templates:read` to read (organization admins and supervisors); `qa_templates:manage` to change (organization admins).

| Method and path | Does |
|---|---|
| `GET /qa/templates?status=active\|archived` | List; the default first |
| `POST /qa/templates` | Create (version 1). The organization's first scorecard becomes the default |
| `GET /qa/templates/{id}` | One scorecard with its version list and how many evaluations used it |
| `PUT /qa/templates/{id}` | Save as a **new version**. Earlier versions, and the evaluations that used them, don't change. `409 template_archived` when archived |
| `POST /qa/templates/{id}/default` | Make it the default (the one every analysed call is scored with) |
| `POST /qa/templates/{id}/archive` / `unarchive` | Archive (also removes the default flag) or restore |

Body of `POST` / `PUT`:

```json
{
  "name": "Support calls",
  "description": "",
  "critical_fail_mode": "cap",
  "cap_percent": 50,
  "criteria": [
    {"key": "greeting", "title": "Greets the customer", "kind": "yes_no", "max_points": 5},
    {"key": "solved", "title": "Resolves the issue", "kind": "scored", "max_points": 10,
     "guidance": "Met when the customer confirms the fix", "allow_na": false},
    {"key": "disclosure", "title": "Reads the recording disclosure", "kind": "yes_no",
     "max_points": 5, "critical": true, "compliance": true}
  ]
}
```

- `key`: 2–40 lowercase letters, digits or `_`, unique in the scorecard; 1–50 criteria; 1–100 points each.
- `critical_fail_mode`: `zero` (a critical criterion not met makes the score 0) or `cap` (the percentage is capped at `cap_percent`).
- `compliance: true` marks an **adherence indicator**: the UI and prompt never call a call "compliant".
- An active name must be unique (case-insensitive): `409 template_name_taken`.

### Scoring rules (computed by code, never by the model)

| Result | yes/no criterion | scored criterion |
|---|---|---|
| `met` | all points | more than 0, up to the maximum (default: the maximum) |
| `partially_met` | not allowed | strictly between 0 and the maximum |
| `not_met` | 0 | 0 |
| `na` (only if `allow_na`) | left out of the maximum | left out of the maximum |
| `insufficient_evidence` | left out of the maximum; needs review | same |

The AI's `met` or `partially_met` needs a quote **verified against the transcript**; without one it becomes `insufficient_evidence`. A critical `not_met` without a quote also sets `needs_review`.

### Evaluations

`evaluations:read` to read; `evaluations:review` to correct and finalize. Visibility follows the call's scope (organization admins: all; supervisors: their teams; agents: **only finalized** evaluations of their own calls). Nobody reviews an evaluation of their own call (`403 own_call`).

| Method and path | Does |
|---|---|
| `GET /calls/{id}/evaluation` | The call's evaluation; `404 no_evaluation` if none is visible yet |
| `POST /calls/{id}/evaluation/retry` | Score again with the current default scorecard (returns the call). `409 qa_not_configured`, `evaluation_reviewed`, `not_evaluable`, `already_processing` |
| `GET /evaluations?status=&needs_review=&agent_id=&page=&page_size=` | The review queue: needing review first, newest first |
| `GET /evaluations/{id}` | One evaluation |
| `POST /evaluations/{id}/scores/{key}/override` | `{"result": "not_met", "points": null, "reason": "…"}` (reason ≥ 3 characters). Recomputes the totals; status becomes `in_review`. `422 invalid_score` / `invalid_result`; `409 evaluation_final`, `no_change` |
| `POST /evaluations/{id}/finalize` | `{"note": "…"}`. `409 undecided_criteria` while any criterion is `insufficient_evidence` |
| `POST /evaluations/{id}/reopen` | `{"reason": "…"}`; organization admins only |

The response keeps the AI's answer (`ai_*`) beside the reviewed one (`final_*`), and `history` lists every override, finalize and reopen (append-only: the app's database role can't change or delete it). `estimated_cost_usd` is shown to organization admins only. `is_test_data: true` means the development mock model produced it.

Once an evaluation is `in_review` or `finalized`, re-transcribing, re-analysing and re-scoring the call are refused (`409 evaluation_reviewed`), so a reviewer's work is never overwritten.

### Pipeline and failure codes

After analysis the call moves `analyzed` → `evaluating` → `completed` (job `evaluate_call`, queue `llm`). Re-analysing a completed call scores it again afterwards.

| Code (on the call while it stays `analyzed`) | Effect |
|---|---|
| `qa_not_configured` (no default scorecard), `analysis_not_configured`, `analysis_config_error` | Waits; picked up by the sweep every 10 minutes once fixed |
| `evaluation_invalid_output` | Still unusable after one repair attempt; score again |
| `transcript_too_long`, `evaluation_failed` | Score again (with a larger model) |

Evaluations are removed with their transcript under transcript retention, because their evidence quotes are transcript text.

## Analytics — `/analytics` (Phase 9)

Needs `analytics:read`. What you see follows your role: organization admins see the whole organization, supervisors the teams they supervise, and agents their own calls (agents count only **finalized** QA scores). Platform admins see platform-wide totals (or one organization's, with `organization_id`) and never per-agent or per-team rows.

Query filters (all optional):

| Filter | Meaning |
|---|---|
| `date_from`, `date_to` | Inclusive dates in the organization's time zone (UTC for the all-organizations platform view). Default: the last 30 days. At most 366 days. Daily buckets up to 62 days, weekly above |
| `team_id`, `agent_id`, `branch_id`, `direction`, `language` | Narrow the calls. A foreign id simply matches nothing |
| `organization_id` | Platform admins only (others get 403) |
| `include_test_data` | `true` to count results from the development mock / test models. Default: left out, and counted in `excluded_test_data` |

A call counts on the day it started (or was uploaded if no start time is given). Unfinished uploads and deleted calls are never counted.

| Method and path | Returns |
|---|---|
| `GET /analytics/overview` | `calls` (total, processed, in progress, failed, minutes, average length); `qa` (evaluations, finalized, average %, critical failures, trend per period); `sentiment` (distribution, average score −1…1, stacked trend); `intents`; `complaints_by_reason` and `objections_by_reason` (counted by the call's reason, because their descriptions are free text); `escalations` (rate and trend); `usage` this month against the plan (organization admins with `subscription:read`; `null` limit = unlimited); `excluded_test_data` |
| `GET /analytics/agents` | Leaderboard: per agent calls, minutes, evaluations, average QA %, critical failures, analysed calls, average sentiment, negative calls, escalations. Sorted by QA (unscored last), then calls. 403 for platform admins |
| `GET /analytics/teams` | The same per team (`id: null` = calls with no team). 403 for platform admins |

## Notifications — `/notifications` (Phase 9)

Needs `notifications:read` and an organization. Everyone sees only their own notifications.

| Method and path | Effect |
|---|---|
| `GET /notifications?unread_only=&page=&page_size=` | Newest first, with `total` and `unread` |
| `GET /notifications/unread-count` | `{"unread": n}` (the bell polls this every 30 s) |
| `POST /notifications/{id}/read` | Marks one read (404 if it isn't yours) |
| `POST /notifications/read-all` | 204 |

| Type | Raised when | To | Emailed if |
|---|---|---|---|
| `call_processed` | The call's last pipeline job finished (transcribed / analysed / scored) | The uploader | `notifications.evaluation_ready` |
| `call_failed` | Processing stopped with a failure code | The uploader | `notifications.processing_failed` |
| `escalation` | Analysis detected an escalation (never from test data) | The team's supervisors and the organization admins | `notifications.escalation` |
| `low_qa_score` | An AI score is below `settings.low_score_threshold` (default 60; never from test data) | The team's supervisors and the organization admins | `notifications.low_score` |
| `usage_limit` | This month's call minutes or the storage reach 80% or 100% of the plan (hourly check; once per month per level) | Organization admins | Always |
| `trial_ending` | The trial ends within 3 days (checked every 6 hours; once a day) | Organization admins | Always |

Each event reaches a person once (deduplicated). Emails go through an outbox swept every minute; a failed send is retried up to 5 times.

## Subscription and usage — `/subscription` (Phase 10)

`GET /subscription` needs `subscription:read` (organization admins). Returns:

| Field | Meaning |
|---|---|
| `subscription` | Plan, status (`trialing`, `active`, `past_due`, `expired`, `cancelled`), trial end and billing period |
| `usage` | This month (organization time zone): minutes used / limit, storage used / limit, seats used (active and invited users) / limit. `null` limit = unlimited |
| `history` | The last 6 months from the usage ledger: transcribed minutes, analysis and QA-scoring tokens, estimated AI cost in USD (`null` if no price is set in AI settings), and `test_events` (test-model runs, not counted) |
| `plans` | The public plan catalogue; `price_monthly_minor` is `null` until prices are decided |
| `billing` | `{"mode": "manual_invoicing", "gateway": null}`: no payment gateway is configured, so nothing is charged online |

**Usage ledger (BIL-03).** Each successful transcription, analysis or QA-scoring job appends one `usage_records` row (seconds of audio, or input and output tokens with the estimated cost). Rows are append-only for the application, deduplicated per job, and outlive the call. Monthly plan limits are still checked on accepted audio minutes (`monthly_minutes_exceeded`), seats on invite (`seat_limit_reached`) and storage on upload.

## Reports — `/reports` (Phase 10)

Need `reports:export` (organization admins and supervisors) and use the analytics filters (`date_from`, `date_to`, `team_id`, `agent_id`, `branch_id`, `direction`, `language`, `include_test_data`) and role scope. Platform admins get `403`. CSV files are UTF-8 with a BOM; cells starting with `= + - @` are prefixed with `'` so spreadsheets don't run them. Every export is audited (`report.exported`).

| Method and path | Report |
|---|---|
| `GET /reports/agents.csv` | RPT-01 agent performance (the leaderboard figures) |
| `GET /reports/teams.csv` | RPT-02 team report |
| `GET /reports/calls.csv` | RPT-03 / RPT-07 one row per call: time, agent, team, direction, language, length, status, references, reason, sentiment, resolution, escalation, QA %, critical failure, QA status, test data, call id. Newest first, at most 50,000 rows |
| `GET /reports/quality` (JSON) and `/reports/quality.csv` | RPT-04 per scorecard criterion: evaluations, met, partly met, not met, N/A, insufficient evidence, pass rate (met out of judged) |

A single call's full report (summary, transcript, evaluation) is the call page itself; printing it from the browser gives a PDF. A server-generated PDF (RPT-08) is P1.

## Platform AI settings — `/platform/ai` (platform admins)

Needs `platform:config.manage`; tenants get `403`.

| Method and path | Body | Success | Notable errors |
|---|---|---|---|
| `GET /platform/ai/transcription` | — | `{settings: {active_profile, profiles[]}, status[{name, key_configured}], available_key_names[], environment, test_provider_allowed}` | |
| `PUT /platform/ai/transcription` | `{active_profile, profiles[]}` (replaces both) | Same as GET. New transcriptions use the active profile. Audited. | `422` |
| `POST /platform/ai/transcription/test` | `{profile}` (saved or not) | `{ok, latency_ms, message, language, segments}` after sending a 2-second test tone | |

A **profile** describes one model on an OpenAI-compatible `POST {base_url}/audio/transcriptions`
API, such as OpenAI, the Hugging Face router or a self-hosted Whisper server.

| Field | Values and notes |
|---|---|
| `name`, `label` | ID and display name |
| `provider` | `openai_compatible`; or `test`, development only |
| `base_url` | https outside development; no credentials or query |
| `model` | The provider's model name |
| `api_key_env` | Name of the variable holding the key. It **must** start with `AI_KEY_`, so no other server secret can ever be sent to a provider. Key values never appear in any response. |
| `response_format` | `diarized_json`, `verbose_json` or `json` |
| `language_param` | `language`, `languages` or `none` |
| `supports_timestamps`, `supports_speakers` | What the model returns |
| `max_upload_mb`, `chunk_minutes`, `timeout_seconds` | Limits used for chunking and requests |
| `extra_params` | Extra form fields, e.g. `chunking_strategy=auto`. Reserved fields can't be overridden |
| `notes` | Free text |

### Analysis models

| Method and path | Body | Success |
|---|---|---|
| `GET /platform/ai/analysis` | — | `{settings: {active_profile, profiles[]}, status[], available_key_names[], environment, test_provider_allowed}` |
| `PUT /platform/ai/analysis` | `{active_profile, profiles[]}` | Same as GET; audited |
| `POST /platform/ai/analysis/test` | `{profile}` | `{ok, latency_ms, message, model, input_tokens, output_tokens, estimated_cost_usd}` from a tiny fixed request |

An analysis profile describes one chat model on an OpenAI-compatible `POST {base_url}/chat/completions` API.

| Field | Values and notes |
|---|---|
| `name`, `label` | ID and display name |
| `provider` | `openai_compatible`; or `test`, the mock, development only |
| `base_url`, `model`, `api_key_env` | As for transcription; the key variable must be `AI_KEY_*` |
| `structured_output` | `json_schema` (strict), `json_object` or `none` (instructions only) |
| `max_tokens_param` | `max_tokens` or `max_completion_tokens` |
| `max_output_tokens`, `context_window_tokens`, `temperature`, `timeout_seconds` | Limits for the request |
| `input_price_per_million`, `output_price_per_million` | US dollars, entered by you. Cost is `null`, unknown, when they're missing |
| `extra_params` | Extra body fields; reserved fields can't be overridden |
| `notes` | Free text |

**Choosing a model:** a 1-hour call is about 25,000 tokens in English and about 50,000 in Telugu or Hindi (estimated conservatively). Choose a model with a context window of at least 64,000 tokens; 128,000 is comfortable.

## Platform — `/platform` (platform admins)

Needs `platform:organizations.manage`. Tenant users get `403`.

| Method and path | Body / query | Success | Notable errors |
|---|---|---|---|
| `GET /platform/organizations` | `q` (name or slug), `status`, `page`, `page_size` | Organizations, newest first, with plan, subscription status, `seats_used`, `seat_limit`, `last_activity_at` | |
| `GET /platform/organizations/{id}` | — | Organization | `404` |
| `POST /platform/organizations/{id}/suspend` | `reason` (3–500 characters) | Organization. Every session in it is revoked and sign-in is refused. | `409 already_suspended`, `409 cancelled` |
| `POST /platform/organizations/{id}/reactivate` | — | Organization; status is taken from its live subscription | `409 not_suspended`, `409 no_live_subscription` |
| `PUT /platform/organizations/{id}/subscription` | `plan_code`, `status` (`trialing`, `active`, `past_due`, `cancelled`), optional `period_end` / `trial_ends_at`, `reason` | Organization. The live subscription is closed and a new one started (history kept); the organization's status follows unless it is suspended. Billing is by invoice: no payment is taken | `422 invalid_plan`, `422 invalid_end`, `409 plan_too_small` (details: seats or storage used against the plan's limit) |

### Processing jobs (PLT-02) — needs `platform:jobs.manage`

| Method and path | Query / body | Success | Notable errors |
|---|---|---|---|
| `GET /platform/jobs` | `status`, `kind`, `organization_id`, `page`, `page_size` | Jobs across organizations (ids, step, status, attempts, error code and message; no call content), `retryable`, and `failed_by_error` counts | |
| `POST /platform/jobs/{id}/retry` | — | `202 {"job_id"}`. Runs the step again **for the call's organization** through the same rules as its admins (busy call, reviewed evaluation and missing model are refused). Audited with the platform admin as the actor | `409 not_retryable` (not failed, or a recording check: upload again), `409 superseded` (a newer job exists), and the call's own errors |

Trials past `trial_ends_at` are marked `expired` by the trial sweep (every 6 hours). Uploads and processing then stop; sign-in and data stay.

## Email links

| Link | Sent by | Lifetime |
|---|---|---|
| `{APP_BASE_URL}/reset-password?token=…` | Forgot password | `PASSWORD_RESET_TTL_MINUTES` (default 30) |
| `{APP_BASE_URL}/accept-invite?token=…` | Invite, resend invite | `INVITE_TTL_HOURS` (default 72) |

Both are single-use. Only a SHA-256 hash of the token is stored.
