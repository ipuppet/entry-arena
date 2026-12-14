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
  echo "未找到 uv，请先安装：https://docs.astral.sh/uv/getting-started/installation/" >&2
  exit 1
fi

echo "==> 同步后端依赖 (uv)"
uv sync --locked

export FLASK_APP=wsgi
export FLASK_DEBUG=0
echo "==> 应用数据库迁移"
uv run --locked flask db upgrade

echo "==> 启动 Flask API: http://127.0.0.1:${BACKEND_PORT}"
uv run --locked flask run --host 127.0.0.1 --port "$BACKEND_PORT" --no-reload &
BACKEND_PID=$!

cleanup() {
  echo
  echo "==> 停止服务"
  kill "$BACKEND_PID" 2>/dev/null || true
  wait "$BACKEND_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

cd "$FRONTEND"
if [ ! -d node_modules ]; then
  echo "==> 安装前端依赖"
  npm install --no-audit --no-fund
fi

echo "==> 启动 Vite: http://127.0.0.1:${FRONTEND_PORT} （/api 代理到 Flask:${BACKEND_PORT}）"
VITE_API_TARGET="http://127.0.0.1:${BACKEND_PORT}" npm run dev -- --port "$FRONTEND_PORT" --host 127.0.0.1
