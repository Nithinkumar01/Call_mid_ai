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
| Queue / cache | Redis 7 (Celery workers from Phase 5) |
| Object storage | S3 API — AWS S3 in production, SeaweedFS locally |
| Frontend | React 19, TypeScript, Vite, Tailwind CSS, TanStack Query, React Router |
| Dev email | Mailpit |

## Prerequisites

- Docker with Compose v2
- Python 3.12+ and Node.js 20+ (for running tests and dev servers on the host)
- GNU Make

## Quick start

```bash
cp .env.example .env          # then fill in every empty secret (see comments in the file)
make setup                    # backend venv + frontend node_modules
make up                       # postgres, redis, storage, mailpit, migrations, api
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
(`callmind_test`) and Redis DB 15, so they never touch development data. Start the stack with
`make up` first.

## Repository layout

```
backend/          FastAPI app (app/), Alembic migrations, tests
frontend/         React SPA
infrastructure/   docker-compose, Postgres init scripts, storage config (Nginx/monitoring later)
docs/             Design documents
```

## Security notes

- Never commit `.env`. Every variable is documented in `.env.example`.
- The API connects as a least-privilege database role (`callmind_app`, `NOBYPASSRLS`);
  migrations run as the schema owner (`callmind_owner`).
- Recordings are stored in a private bucket and served only through short-lived signed URLs.
