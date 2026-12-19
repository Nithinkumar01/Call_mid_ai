# syntax=docker/dockerfile:1
# CallMind AI backend image (API, migrations; Celery workers from Phase 5).
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

FROM base AS deps
COPY requirements.txt /tmp/requirements.txt
RUN python -m venv /opt/venv && /opt/venv/bin/pip install -r /tmp/requirements.txt

FROM base AS runtime
RUN groupadd --system --gid 10001 callmind \
 && useradd --system --uid 10001 --gid callmind --home-dir /app --shell /usr/sbin/nologin callmind
COPY --from=deps /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"
WORKDIR /app
COPY --chown=callmind:callmind alembic.ini ./
COPY --chown=callmind:callmind alembic ./alembic
COPY --chown=callmind:callmind app ./app
USER callmind
EXPOSE 8000
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--no-server-header"]
