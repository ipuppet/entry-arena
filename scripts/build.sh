#!/usr/bin/env bash
# Build the standalone Vue frontend.  The output in frontend/dist is deployed
# separately (static host / Nginx / CDN); Flask does not serve it.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FRONTEND="$ROOT/frontend"

cd "$FRONTEND"

if [ ! -d node_modules ]; then
  echo "==> 安装前端依赖"
  npm install --no-audit --no-fund
fi

echo "==> 构建前端 (vite build)"
npm run build

echo "完成：构建产物在 frontend/dist，请将其独立部署到静态站点。"
echo "API 地址由构建时的 VITE_API_BASE_URL 决定；后端需配置 FRONTEND_ORIGINS。"
