#!/usr/bin/env bash
# Development: Flask API on :5000 (reload disabled) + Vite dev server on :5173
# (proxies /api, including its WebSocket upgrades, to Flask).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND="$ROOT/backend"
FRONTEND="$ROOT/frontend"
BACKEND_PORT="${BACKEND_PORT:-5000}"
FRONTEND_PORT="${FRONTEND_PORT:-5173}"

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
if [ -z "${REDIS_URL:-}" ] && [ ! -f "$BACKEND/.env" ]; then
  echo "Redis not configured: set REDIS_URL=redis://... or create backend/.env" >&2
  exit 1
fi

echo "==> Syncing backend dependencies (uv)"
uv sync --locked

export FLASK_APP=wsgi
export FLASK_DEBUG=0
echo "==> Applying database migrations (PostgreSQL)"
uv run --locked flask db upgrade

echo "==> Starting Flask API: http://127.0.0.1:${BACKEND_PORT}"
uv run --locked flask run --host 127.0.0.1 --port "$BACKEND_PORT" --no-reload &
BACKEND_PID=$!

cleanup() {
  echo
  echo "==> Stopping services"
  kill "$BACKEND_PID" 2>/dev/null || true
  wait "$BACKEND_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

cd "$FRONTEND"
if [ ! -d node_modules ] || [ package-lock.json -nt node_modules/.package-lock.json ]; then
  echo "==> Installing frontend dependencies (npm ci)"
  npm ci --no-audit --no-fund
fi

echo "==> Starting Vite: http://127.0.0.1:${FRONTEND_PORT} (/api proxied to Flask:${BACKEND_PORT})"
VITE_API_TARGET="http://127.0.0.1:${BACKEND_PORT}" npm run dev -- --port "$FRONTEND_PORT" --host 127.0.0.1
