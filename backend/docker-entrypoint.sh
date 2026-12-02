#!/usr/bin/env bash
set -euo pipefail

if [ "${RUN_MIGRATIONS:-true}" = "true" ]; then
  echo "[AlgoSphere] Applying Alembic database migrations..."
  alembic upgrade head
fi

exec uvicorn backend.app.main:app --host 0.0.0.0 --port 8000 --workers "${UVICORN_WORKERS:-1}"
