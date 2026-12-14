#!/bin/sh
set -eu

APP_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
DATA_DIR="${DATA_DIR:-/data}"
mkdir -p "$DATA_DIR"

export FLASK_APP="${FLASK_APP:-wsgi}"
export DATABASE_URL="${DATABASE_URL:-sqlite:////data/entry-arena.db}"

# Reuse a generated key across restarts so sessions survive container restarts.
if [ -z "${SECRET_KEY:-}" ]; then
  SECRET_FILE="$DATA_DIR/.secret_key"
  if [ ! -s "$SECRET_FILE" ]; then
    (umask 077 && python -c 'import secrets; print(secrets.token_hex(32))' > "$SECRET_FILE")
  fi
  SECRET_KEY="$(cat "$SECRET_FILE")"
  export SECRET_KEY
fi

cd "$APP_DIR"

echo "==> 应用数据库迁移"
flask db upgrade

echo "==> 检查管理员账号"
python - <<'PY'
import os
import secrets
import sys

from sqlalchemy import select

from app import create_app
from app.extensions import db
from app.models.user import User
from app.utils import USERNAME_RE

app = create_app()
username = os.environ.get("ADMIN_USERNAME", "admin").strip().lower()
password = os.environ.get("ADMIN_PASSWORD", "")

with app.app_context():
    admin = db.session.scalar(
        select(User).where(User.role == "admin", User.is_active.is_(True)).limit(1)
    )
    if admin is not None:
        print(f"已有管理员账号，跳过创建：{admin.username}")
    else:
        generated = False
        if not username or not USERNAME_RE.fullmatch(username):
            print(
                "ADMIN_USERNAME 须为 3–32 位字母、数字、下划线、点或短横线",
                file=sys.stderr,
            )
            raise SystemExit(2)
        if not password:
            password = secrets.token_urlsafe(18)
            generated = True
        if len(password) < app.config.get("PASSWORD_MIN_LENGTH", 8):
            print("ADMIN_PASSWORD 长度至少 8 位", file=sys.stderr)
            raise SystemExit(2)
        user = User(
            username=username,
            nickname="管理员",
            branch="总行",
            role="admin",
            is_active=True,
        )
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        print("=" * 64)
        print(f"已创建管理员：{username}")
        if generated:
            print(f"自动生成的管理员初始密码：{password}")
            print("请登录后立即在右上角「修改密码」中修改初始密码。")
        print("=" * 64)
PY

case "${SEED_DEMO:-false}" in
  1|true|TRUE|yes|YES|on|ON)
    echo "==> 创建内置示例题库"
    flask seed-demo \
      --admin-username "${ADMIN_USERNAME:-admin}" \
      --questions "${DEMO_QUESTIONS:-10}"
    ;;
esac

echo "==> 启动后端 API: http://0.0.0.0:${PORT:-8000}"
exec gunicorn \
  --worker-class gthread \
  --workers 1 \
  --threads "${THREADS:-64}" \
  --bind "0.0.0.0:${PORT:-8000}" \
  --access-logfile - \
  --error-logfile - \
  wsgi:app
