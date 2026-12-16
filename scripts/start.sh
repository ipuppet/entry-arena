#!/usr/bin/env bash
# Backend only: migrate and serve the JSON/WebSocket API with Gunicorn.
# The frontend is built/deployed separately (see scripts/build.sh and README).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND="$ROOT/backend"
# Bind to loopback by default.  Set HOST=0.0.0.0 explicitly for LAN access,
# and put the service behind an HTTPS reverse proxy for that deployment.
HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-8000}"

cd "$BACKEND"
if ! command -v uv >/dev/null 2>&1; then
  echo "uv not found: install it first: https://docs.astral.sh/uv/getting-started/installation/" >&2
  exit 1
fi

# PostgreSQL 是唯一支持的数据库：从环境变量或 backend/.env 读取 DATABASE_URL。
if [ -z "${DATABASE_URL:-}" ] && [ ! -f "$BACKEND/.env" ]; then
  echo "Database not configured: set DATABASE_URL=postgresql+psycopg://... or create backend/.env" >&2
  exit 1
fi

echo "==> Syncing backend dependencies (uv)"
uv sync --locked --no-dev

export FLASK_APP=wsgi
echo "==> Applying database migrations (PostgreSQL)"
uv run --locked --no-dev flask db upgrade

echo "==> Starting backend API: http://${HOST}:${PORT}"
echo "    WebSocket: ws://${HOST}:${PORT}/api/competitions/<uuid>/ws"
# A single worker keeps the in-process WebSocket fan-out and rate limiter
# coherent.  Threads are required because each open WebSocket holds one.
# The database is PostgreSQL now, but the single-process hub/lock/limiter
# still means multi-worker deployments need Redis (or similar) first.
exec uv run --locked --no-dev gunicorn \
  --worker-class gthread \
  --workers 1 \
  --threads "${THREADS:-64}" \
  --bind "${HOST}:${PORT}" \
  wsgi:app
