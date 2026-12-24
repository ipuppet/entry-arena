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
# Redis 承载限流、分布式锁、WebSocket 广播和比赛调度。
if [ -z "${REDIS_URL:-}" ] && [ ! -f "$BACKEND/.env" ]; then
  echo "Redis not configured: set REDIS_URL=redis://... or create backend/.env" >&2
  exit 1
fi

echo "==> Syncing backend dependencies (uv)"
uv sync --locked --no-dev

export FLASK_APP=wsgi
echo "==> Applying database migrations (PostgreSQL)"
uv run --locked --no-dev flask db upgrade

echo "==> Starting backend API: http://${HOST}:${PORT}"
echo "    WebSocket: ws://${HOST}:${PORT}/api/competitions/<uuid>/ws"
# Redis shares rate limits, locks, realtime fan-out and scheduler election
# across workers, so multiple Gunicorn workers are safe.  Threads are still
# required because each open WebSocket holds one.
exec uv run --locked --no-dev gunicorn \
  --worker-class gthread \
  --workers "${WORKERS:-2}" \
  --threads "${THREADS:-64}" \
  --bind "${HOST}:${PORT}" \
  wsgi:app
