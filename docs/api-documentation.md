# CallMind AI — API reference

Base path: `/api/v1`. Interactive OpenAPI docs are served at `/api/docs` outside production.
This page covers the endpoints that exist today (Phase 3). Each later phase adds its own section.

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
| `platform_admin` | Platform | No (platform tooling arrives later) |
| `org_admin` | Whole organization | Read and manage |
| `supervisor` | Team (only themselves until teams arrive in Phase 4) | Read |
| `agent` | Own records | None |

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
| `GET /users` | `q` (name, email or employee code), `status` (`invited`, `active`, `disabled`), `role`, `branch_id`, `page`, `page_size` | Page of users, limited to the caller's data scope | `403` |
| `POST /users` | `email, full_name, role (org_admin, supervisor, agent), employee_code?, phone?, branch_id?` | `201` invited user. An invitation email with a one-time link is sent. | `409 seat_limit_reached`, `409 email_taken`, `409 employee_code_taken`, `422 invalid_branch` |
| `GET /users/{id}` | — | User | `404` |
| `PATCH /users/{id}` | `full_name?, phone?, employee_code?, branch_id?` | User | `409`, `422 invalid_branch` |
| `PUT /users/{id}/roles` | `roles: [...]` | User | `409 cannot_change_own_roles`, `409 last_admin` |
| `POST /users/{id}/deactivate` | — | User (`disabled`); their sessions are revoked at once | `409 cannot_deactivate_self`, `409 last_admin` |
| `POST /users/{id}/reactivate` | — | User | `409 seat_limit_reached` |
| `POST /users/{id}/resend-invite` | — | `204`; previous invitation links stop working | `409 not_invited` |

Seats count every user who isn't deactivated, invited users included. The limit comes from the
organization's plan (trial: 5).

An organization always keeps at least one active admin. The check is serialized per organization,
so two admins demoting each other at the same moment cannot both succeed.

## Email links

| Link | Sent by | Lifetime |
|---|---|---|
| `{APP_BASE_URL}/reset-password?token=…` | Forgot password | `PASSWORD_RESET_TTL_MINUTES` (default 30) |
| `{APP_BASE_URL}/accept-invite?token=…` | Invite, resend invite | `INVITE_TTL_HOURS` (default 72) |

Both are single-use. Only a SHA-256 hash of the token is stored.
