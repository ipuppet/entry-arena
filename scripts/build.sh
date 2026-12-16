#!/usr/bin/env bash
# Build the standalone Vue frontend.  The output in frontend/dist is deployed
# separately (static host / Nginx / CDN); Flask does not serve it.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FRONTEND="$ROOT/frontend"

cd "$FRONTEND"

if ! command -v npm >/dev/null 2>&1; then
  echo "npm not found: install Node.js (>= 20) first" >&2
  exit 1
fi

# 依据 package-lock.json 安装，避免 npm install 解析出与锁文件不同的版本。
if [ ! -d node_modules ] || [ package-lock.json -nt node_modules/.package-lock.json ]; then
  echo "==> Installing frontend dependencies (npm ci)"
  npm ci --no-audit --no-fund
fi

echo "==> Linting (eslint)"
npm run lint

echo "==> Building frontend (vite build)"
npm run build

echo "Done: build output is in frontend/dist; deploy it to a static host separately."
echo "The API URL is determined at build time by VITE_API_BASE_URL; configure FRONTEND_ORIGINS on the backend."
