# CallMind AI — API reference

Base path: `/api/v1`. Interactive OpenAPI docs are served at `/api/docs` outside production.
This page covers the endpoints that exist today (Phases 3–4). Each later phase adds its own section.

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
- **Rate limits.** `429` responses carry `Retry-After` (seconds).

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

`settings` is merged into the stored value, so a PATCH may send only the keys it changes:

```json
{
  "allowed_languages": ["en", "hi", "te"],
  "agents_can_upload": false,
  "notifications": { "evaluation_ready": true, "processing_failed": true, "weekly_summary": false }
}
```

The default language must be one of `allowed_languages`. Every change is written to the audit log
with the list of fields changed. Not in effect yet: notification emails (Module 12),
`agents_can_upload` (enforced from Phase 5) and the retention deletion job (later phase).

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

## Platform — `/platform` (platform admins)

Needs `platform:organizations.manage`. Tenant users get `403`.

| Method and path | Body / query | Success | Notable errors |
|---|---|---|---|
| `GET /platform/organizations` | `q` (name or slug), `status`, `page`, `page_size` | Organizations, newest first, with plan, subscription status, `seats_used`, `seat_limit`, `last_activity_at` | |
| `GET /platform/organizations/{id}` | — | Organization | `404` |
| `POST /platform/organizations/{id}/suspend` | `reason` (3–500 characters) | Organization. Every session in it is revoked and sign-in is refused. | `409 already_suspended`, `409 cancelled` |
| `POST /platform/organizations/{id}/reactivate` | — | Organization; status is taken from its live subscription | `409 not_suspended`, `409 no_live_subscription` |

## Email links

| Link | Sent by | Lifetime |
|---|---|---|
| `{APP_BASE_URL}/reset-password?token=…` | Forgot password | `PASSWORD_RESET_TTL_MINUTES` (default 30) |
| `{APP_BASE_URL}/accept-invite?token=…` | Invite, resend invite | `INVITE_TTL_HOURS` (default 72) |

Both are single-use. Only a SHA-256 hash of the token is stored.
