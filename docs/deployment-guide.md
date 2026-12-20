# CallMind AI — Deployment Guide

This guide puts CallMind AI on one Linux server with Docker Compose, with automatic HTTPS,
daily backups and a tested restore. It covers the first install, upgrades, rollback and
moving to managed services later.

## 1. What runs where

| Service | Image | Role | Memory limit |
|---|---|---|---|
| `web` | `callmind-web` (Caddy + built React app) | HTTPS on ports 80/443, serves the app, proxies `/api` and `/health` | 128 MB |
| `api` | `callmind-backend` | FastAPI (uvicorn, `API_WORKERS` processes) | 640 MB |
| `worker` | `callmind-backend` | Celery jobs: transcription, AI analysis, scoring | 768 MB |
| `beat` | `callmind-backend` | Scheduler: sweeps, e-mail outbox, trials, retention. Run exactly one. | 192 MB |
| `bootstrap` | `callmind-backend` | Runs on every start: database migrations and bucket setup, then exits | 256 MB |
| `postgres` | `postgres:16-alpine` | Database with Row-Level Security | 768 MB |
| `redis` | `redis:7-alpine` | Job queue and rate limits (append-only file on) | 256 MB |
| `storage` | SeaweedFS (optional) | S3-compatible recordings bucket; skip it if you use external S3 | 512 MB |

Only `web` publishes ports. Everything else is reachable only inside the Compose network.

Files:

- `infrastructure/docker-compose.prod.yml`: the stack.
- `.env.production.example`: every setting, as a template for `.env.production`.
- `infrastructure/caddy/Caddyfile`: HTTPS, security headers, caching and the proxy.
- `infrastructure/caddy/optional/storage.caddy`: the public site for bundled storage.
- `scripts/backup.sh`, `scripts/restore.sh`: backups and restores.
- `.github/workflows/ci.yml`: CI.

## 2. Server and DNS

- **Server:** Ubuntu 24.04 LTS, at least 2 vCPU, 4 GB RAM and 40 GB SSD, plus room for
  recordings when storage is bundled. A typical recording is about 1 MB per minute.
- **Firewall:** allow 22 (SSH, preferably from your own IP only), 80 and 443. Nothing else.
- **DNS:** point an `A` (and `AAAA`) record for the app name (e.g. `app.example.com`) at the
  server. With bundled storage, also point a second name (e.g. `files.example.com`) at it.
  Create the records before the first start, because Caddy requests the certificates then.

Install Docker:

```bash
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker "$USER"   # log out and in again
docker compose version            # needs v2.24 or newer
```

## 3. First install

```bash
git clone <your repository> /opt/callmind && cd /opt/callmind
cp .env.production.example .env.production
chmod 600 .env.production
```

Edit `.env.production`:

1. Set `APP_DOMAIN`, `APP_BASE_URL` and `CORS_ORIGINS` to the app name, with `https://`
   where needed. Set `ACME_EMAIL`.
2. Replace every `CHANGE_ME` with a generated secret:
   `openssl rand -base64 48 | tr -d '/+='`. `SECRET_KEY` must be at least 32 characters.
3. **Storage**, pick one:
   - **Bundled (SeaweedFS):** keep `S3_ENDPOINT_URL=http://storage:8333` and set
     `STORAGE_DOMAIN`, `STORAGE_ORIGIN` and `S3_PUBLIC_ENDPOINT_URL` to `https://<files name>`.
     Turn on its HTTPS site:
     `cp infrastructure/caddy/optional/storage.caddy infrastructure/caddy/sites/`.
   - **External S3** (AWS S3, Cloudflare R2, Backblaze B2, etc.): create a private bucket and
     an access key limited to it. Set `S3_ENDPOINT_URL` / `S3_PUBLIC_ENDPOINT_URL` to the
     provider endpoint (leave both empty for AWS) and `S3_FORCE_PATH_STYLE=false`. Set
     `STORAGE_ORIGIN` to the URL browsers upload to. Start the stack with `--scale storage=0`
     (section 4).
4. **E-mail:** set the `SMTP_*` settings and `EMAIL_FROM` for your mail provider. Password
   resets and invitations depend on them.
5. **AI:** add provider keys as `AI_KEY_<NAME>` (e.g. `AI_KEY_OPENAI`). Then choose the
   models in **Platform › AI Settings**. Until then, processing uses the mock provider.

The API refuses to start in production if `SECRET_KEY` is a placeholder, if any origin is
not `https`, or if `*` appears in `CORS_ORIGINS`.

Start it:

```bash
docker compose -f infrastructure/docker-compose.prod.yml --env-file .env.production up -d --build
docker compose -f infrastructure/docker-compose.prod.yml --env-file .env.production ps
```

To save typing, set the variables Docker Compose reads on its own:

```bash
export COMPOSE_FILE=infrastructure/docker-compose.prod.yml COMPOSE_ENV_FILES=.env.production
export CALLMIND_ENV_FILE=$PWD/.env.production
```

The commands below assume these are set.

Create the first Platform Super Admin. The password is read from the prompt, so it is not
kept in shell history:

```bash
docker compose run --rm api python -m app.cli create-platform-admin \
  --email ops@yourcompany.com --name "Ops Admin"
```

Sign in at `https://<app name>`, create the first organization under **Platform ›
Organizations**, choose its plan, and invite its admin.

**Checks:**

- `curl -fsS https://<app name>/health/ready` returns `{"status":"ok",...}`, which means the
  database, Redis and storage are reachable.
- Upload a short recording and confirm it reaches **Completed**.

## 4. External S3 or managed database

- **External S3:** run `up -d --scale storage=0` and leave `infrastructure/caddy/sites/`
  empty. The bootstrap service configures CORS on the bucket for `APP_BASE_URL`.
- **Managed PostgreSQL** (RDS, Cloud SQL, etc.): create the owner and app roles and the
  grants by running the statements in `infrastructure/postgres/init/01-roles-and-databases.sh`
  by hand. On services without `BYPASSRLS`, ask the provider how to grant it to the owner role.
  Set `DB_HOST` in `.env.production`, remove `DB_HOST: postgres` from the compose file, and
  scale `postgres` to 0.

## 5. Upgrades

```bash
git pull
scripts/backup.sh                                       # always back up first
export CALLMIND_VERSION=$(git rev-parse --short HEAD)   # tag the images with the commit
docker compose up -d --build
docker compose ps && curl -fsS https://<app name>/health/ready
```

`bootstrap` runs `alembic upgrade head` before `api`, `worker` and `beat` start. If a
migration fails, the app containers do not start and the old database is untouched. Read
`docker compose logs bootstrap`.

## 6. Rollback

- **Code only, no new migrations:** check out the previous commit, set `CALLMIND_VERSION`
  to its images (or rebuild), then `docker compose up -d`.
- **After a migration:** the migrations have downgrade steps. Run
  `docker compose run --rm bootstrap alembic downgrade <revision>` *before* starting the
  older code. If a downgrade would lose data, restore the backup taken before the upgrade
  instead (section 7).

## 7. Backups and restore

```bash
scripts/backup.sh                                     # database + recordings → backups/<time>/
scripts/restore.sh --drill backups/20270101T020000Z   # test a backup safely
scripts/restore.sh --replace backups/20270101T020000Z # disaster recovery (asks to confirm)
```

- **The database** is saved with `pg_dump -Fc` (consistent while the app runs), along with
  exact row counts per table.
- **Recordings** are copied into `backups/storage/`, which only downloads new objects. Each
  backup keeps the manifest of the bucket at that time, with sizes and SHA-256, so a restore
  brings back exactly that set.
- **Retention:** backup folders older than `BACKUP_KEEP_DAYS` (default 14) are deleted.
  `backups/storage/` is never pruned, so old manifests can always be restored.
- **Drill:** restores into a scratch database (`callmind_restore_drill`) and a scratch bucket
  (`callmind-restore-drill`). It then compares row counts, schema version, RLS and the app
  role's access, checks the recordings, and removes the scratch copies. The live data is
  never touched. Run a drill after the first backup and then monthly.
- **Off-site:** a backup on the same server does not survive losing the server. Copy
  `backups/` elsewhere after each run, for example with
  `rclone sync backups remote:callmind-backups` or restic.
- **Schedule:** run it from cron as the deploy user:

  ```
  15 2 * * * cd /opt/callmind && scripts/backup.sh >> backups/backup.log 2>&1
  ```

- **Redis** holds only queues and rate-limit counters. Jobs are recorded in PostgreSQL and
  re-dispatched by the sweeper, so Redis is not backed up.
- **Caddy's certificates** (`caddy_data` volume) are re-issued automatically if lost.

## 8. Operations

| Task | Command |
|---|---|
| Status / health | `docker compose ps` · `curl https://<app>/health/ready` |
| Logs (JSON, rotated at 10 MB × 5) | `docker compose logs -f api worker` |
| Retry failed jobs | **Platform › Jobs** in the app |
| More processing throughput | raise `WORKER_CONCURRENCY` (about 300 MB per process), or run `--scale worker=2` |
| More API capacity | raise `API_WORKERS` (about 150 MB each) and the api memory limit |
| Rotate a secret | edit `.env.production`, then `docker compose up -d` |
| Dependency scan | `make audit` (also runs in CI) |

Rotating `SECRET_KEY` ends every access token (15 minutes long at most). Browsers then
renew them with their refresh token, so nobody has to sign in again. Rotating a database
password also needs `ALTER ROLE ... PASSWORD` in PostgreSQL first.

## 9. CI

`.github/workflows/ci.yml` runs on every push and pull request. It has four jobs:

- **backend:** ruff, mypy and pytest against real Postgres, Redis and storage.
- **frontend:** eslint, tsc, vitest and the production build.
- **audit:** pip-audit and npm audit.
- **images:** checks the production compose file and the Caddy configuration, and builds both
  images.

Protect the `main` branch so that changes merge only after CI passes.

## 10. Before going live

- [ ] DNS, firewall (22/80/443 only), SSH keys only, unattended security upgrades on.
- [ ] `.env.production` filled in, `chmod 600`, and a copy in a password manager.
- [ ] `/health/ready` is OK; HTTPS certificate is valid; `http://` redirects to `https://`.
- [ ] A test upload completes end to end; password-reset e-mail arrives.
- [ ] First backup taken, drill passed, and the off-site copy confirmed.
- [ ] AI keys added and models chosen; plans and prices set.
- [ ] Privacy notice and call-recording consent text reviewed by a lawyer.
