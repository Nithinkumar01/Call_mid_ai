# CallMind AI

Multi-tenant AI contact-center intelligence platform: call recording ingestion, transcription,
AI conversation analysis, configurable QA scoring and supervisor analytics.

> **Status:** early development (see [DEVELOPMENT_STATUS.md](DEVELOPMENT_STATUS.md)).
> Requirements: [MASTER_REQUIREMENTS.md](MASTER_REQUIREMENTS.md) · Design: [ARCHITECTURE.md](ARCHITECTURE.md)

## Stack

| Layer | Technology |
|---|---|
| API | Python 3.12+, FastAPI, SQLAlchemy 2 (async), Pydantic v2, Alembic |
| Database | PostgreSQL 16 with Row-Level Security for tenant isolation |
| Background jobs | Celery 5 on Redis 7 (validation, email, scheduled maintenance) |
| Media | ffmpeg / ffprobe (recording validation) |
| Object storage | S3 API — AWS S3 in production, SeaweedFS locally |
| Frontend | React 19, TypeScript, Vite, Tailwind CSS, TanStack Query, React Router |
| Dev email | Mailpit |

## Prerequisites

- Docker with Compose v2
- Python 3.12+ and Node.js 20+ (for running tests and dev servers on the host)
- GNU Make
- ffmpeg on the host, for the backend tests that validate real audio (`sudo apt install -y ffmpeg`).
  The Docker images include it already.

## Quick start

```bash
cp .env.example .env          # then fill in every empty secret (see comments in the file)
make setup                    # backend venv + frontend node_modules
make up                       # postgres, redis, storage, mailpit, migrations, api, worker
make ps                       # all services should be healthy
```

Generate secrets with `python3 -c "import secrets; print(secrets.token_urlsafe(48))"`.

| URL | What |
|---|---|
| http://localhost:8000/health/ready | Readiness (database, Redis, storage) |
| http://localhost:8000/api/docs | Interactive API documentation (disabled in production) |
| http://localhost:5173 | Frontend (`make web`) |
| http://localhost:8025 | Mailpit — development inbox |

All ports bind to `127.0.0.1` only.

### First sign-in

- **Organization admin:** open http://localhost:5173/register and create an organization
  (trial plan). Invite employees from **Employees**. Invitation and password-reset emails arrive
  in Mailpit at http://localhost:8025 during development.
- **Platform super admin** (no self-service sign-up, by design):

  ```bash
  cd backend && .venv/bin/python -m app.cli create-platform-admin \
      --email admin@yourcompany.com --name "Platform Admin"
  # prompts for the password (or set CALLMIND_ADMIN_PASSWORD for scripted use)
  ```

  Inside Docker: `docker compose -f infrastructure/docker-compose.yml --env-file .env run --rm
  bootstrap python -m app.cli create-platform-admin --email … --name …`.

## Common commands

```bash
make help          # list all commands
make test          # backend + frontend tests
make check         # lint + type-check + tests (what CI runs)
make api           # run the API on the host with auto-reload
make web           # frontend dev server (proxies /api to :8000)
make migrate       # apply database migrations
make migration m="describe change"   # create a new migration
make logs s=api    # follow a service's logs
```

Backend tests run against the real compose services using a separate database
(`callmind_test`), Redis DBs 14–15 and the `callmind-test-recordings` bucket, so they never touch
development data. Start the stack with `make up` first. Recording tests encode and probe real
audio, so they need `ffmpeg` and `ffprobe` on the host.

### Background worker

`make up` starts one Celery worker (`worker` service) that validates uploaded recordings,
sends email and runs the scheduled maintenance:
- re-dispatching lost jobs;
- expiring abandoned uploads;
- audio retention;
- session cleanup.

`make logs s=worker` follows it. Without a worker, uploads stay at "Checking audio"; nothing is
lost, and the jobs run once a worker is available.

### AI models (transcription and analysis)

No AI provider is built in. A platform admin chooses the models in the app under
**AI settings**: any OpenAI-compatible service (OpenAI, the Hugging Face router, or a
self-hosted Whisper, vLLM or Ollama server).

1. Add each key to `.env` as `AI_KEY_<NAME>`, for example `AI_KEY_OPENAI=…`, and run `make up`.
   Only `AI_KEY_*` variables can be used as keys, and keys never reach the browser.
2. In AI settings, add a model from a preset, enter the model name (and, for analysis, its
   prices), click **Test connection**, and select it.

Until a model is selected, calls wait at "Waiting for transcription" or "Transcribed". In
development, test models produce clearly labelled fake data for trying the screens. For
analysis, choose a model with a context window of at least 64,000 tokens (a 1-hour Telugu call
is about 50,000 tokens). See [docs/api-documentation.md](docs/api-documentation.md).

## Repository layout

```
backend/          FastAPI app (app/), Alembic migrations, tests
frontend/         React SPA
infrastructure/   docker-compose, Postgres init scripts, storage config (Nginx/monitoring later)
docs/             Design documents: database-design.md, api-documentation.md
```

## Security notes

- Never commit `.env`. Every variable is documented in `.env.example`.
- The API connects as a least-privilege database role (`callmind_app`, `NOBYPASSRLS`);
  migrations run as the schema owner (`callmind_owner`).
- Recordings are stored in a private bucket and served only through short-lived signed URLs.
- Passwords are hashed with Argon2id. Access tokens (15 min) live only in browser memory; the
  rotating refresh token is an `httpOnly`, `SameSite=Strict` cookie. See
  [docs/api-documentation.md](docs/api-documentation.md).
- For real email delivery set `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`,
  `SMTP_STARTTLS` and `EMAIL_FROM`, and set `APP_BASE_URL` to the public https URL so email links
  work.
