# CallMind AI — developer shortcuts. Run `make help` for the list.
COMPOSE := docker compose -f infrastructure/docker-compose.yml --env-file .env
PY      := backend/.venv/bin

.PHONY: help setup up down restart ps logs build migrate migration api web test test-backend test-frontend lint typecheck fmt audit check prod-config backup restore-drill

help:            ## Show this help
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-15s %s\n", $$1, $$2}'

setup:           ## Install backend (venv) and frontend dependencies
	cd backend && python3 -m venv .venv && .venv/bin/pip install -q -r requirements-dev.txt
	cd frontend && npm install --no-audit --no-fund

up:              ## Start the full stack (db, redis, storage, mail, migrations, api, worker)
	$(COMPOSE) up -d --build

down:            ## Stop the stack (data volumes are kept)
	$(COMPOSE) down

restart: down up ## Restart the stack

ps:              ## Show service status
	$(COMPOSE) ps

logs:            ## Follow logs (e.g. make logs s=api)
	$(COMPOSE) logs -f $(s)

build:           ## Build the backend image
	$(COMPOSE) build bootstrap

migrate:         ## Apply database migrations (local venv, owner role)
	cd backend && .venv/bin/alembic upgrade head

migration:       ## Create a migration: make migration m="add teams"
	cd backend && .venv/bin/alembic revision --autogenerate -m "$(m)"

api:             ## Run the API locally with auto-reload (needs `make up` services)
	cd backend && .venv/bin/uvicorn app.main:create_app --factory --reload --port 8000

web:             ## Run the frontend dev server on http://localhost:5173
	cd frontend && npm run dev

test-backend:    ## Backend tests (real Postgres/Redis/storage from docker compose)
	cd backend && .venv/bin/pytest

test-frontend:   ## Frontend tests
	cd frontend && npm test

test: test-backend test-frontend ## All tests

lint:            ## Lint backend and frontend
	cd backend && .venv/bin/ruff check . && .venv/bin/ruff format --check .
	cd frontend && npm run lint

typecheck:       ## Type-check backend (mypy strict) and frontend (tsc)
	cd backend && .venv/bin/mypy app
	cd frontend && npm run typecheck

fmt:             ## Auto-format backend code
	cd backend && .venv/bin/ruff check --fix . && .venv/bin/ruff format .

audit:           ## Dependency vulnerability scans (SEC-09): pip-audit and npm audit
	pipx run pip-audit --no-deps --disable-pip -r backend/requirements.txt -r backend/requirements-dev.txt
	cd frontend && npm audit --audit-level=high

check: lint typecheck test ## Everything CI runs

# --- Production (see docs/deployment-guide.md) ---------------------------------------------
prod-config:     ## Validate the production compose file against .env.production.example
	CALLMIND_ENV_FILE=../.env.production.example docker compose -f infrastructure/docker-compose.prod.yml --env-file .env.production.example config -q && echo "production compose file is valid"

backup:          ## Back up the database and recordings (dev stack: make backup env=dev)
	$(if $(filter dev,$(env)),ENV_FILE=.env COMPOSE_FILE_PATH=infrastructure/docker-compose.yml) scripts/backup.sh

restore-drill:   ## Restore a backup into scratch copies and compare: make restore-drill b=backups/<time>
	$(if $(filter dev,$(env)),ENV_FILE=.env COMPOSE_FILE_PATH=infrastructure/docker-compose.yml) scripts/restore.sh --drill $(b)
