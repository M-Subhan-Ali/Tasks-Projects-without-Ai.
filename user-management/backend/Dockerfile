# User Management API: FastAPI + Alembic, for PostgreSQL (see ../docker-compose.yml).
#
# On every start the container:
#   1. runs `alembic upgrade head`, so the database always has the latest schema;
#   2. starts the API with Uvicorn on port 8000.
# DATABASE_URL, JWT_SECRET and the other settings come from the environment
# (docker-compose.yml reads them from ../.env). None are built into the image.

FROM python:3.13-slim

# No .pyc files in the image; log lines appear at once in `docker compose logs`.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Dependencies first: this layer is reused until requirements.txt changes,
# so editing the code doesn't reinstall every package.
COPY requirements.txt .
RUN pip install -r requirements.txt

# Only what the API and its migrations need (see .dockerignore).
COPY alembic.ini .
COPY alembic ./alembic
COPY app ./app
COPY scripts ./scripts

# Don't run as root inside the container.
RUN useradd --create-home --uid 10001 appuser
USER appuser

EXPOSE 8000

# `exec` replaces the shell with Uvicorn, so `docker compose stop` (SIGTERM)
# reaches Uvicorn and it shuts down cleanly. `&&`: if a migration fails, the
# API does not start on a half-migrated database.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-access-log"]
