"""Small shared helpers: UTC timestamps, JSON payload access, pagination, text cleaning."""

from __future__ import annotations

import math
import re
from datetime import datetime, timezone

from flask import current_app, request

from app.errors import ApiError


def utcnow() -> datetime:
    """Naive UTC datetime (stored in PostgreSQL timestamp without time zone)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def to_iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value.isoformat(timespec="seconds") + "Z"


def to_iso_ms(value: datetime | None) -> str | None:
    """UTC ISO8601 with millisecond precision (for timing metadata)."""
    if value is None:
        return None
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value.isoformat(timespec="milliseconds") + "Z"


def json_body() -> dict:
    """Return the JSON object body or raise a friendly 400."""
    data = request.get_json(silent=True)
    if data is None and not request.get_data():
        return {}
    if not isinstance(data, dict):
        raise ApiError("INVALID_JSON", "请求体必须是 JSON 对象", 400)
    _reject_non_finite(data)
    return data


def _reject_non_finite(value) -> None:
    """Python's json parser accepts NaN/Infinity; the public API does not."""
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ApiError("INVALID_JSON", "JSON 数值不能是 NaN 或 Infinity", 400)
    elif isinstance(value, dict):
        for item in value.values():
            _reject_non_finite(item)
    elif isinstance(value, list):
        for item in value:
            _reject_non_finite(item)


def parse_pagination():
    """Parse `page` / `page_size`, clamped to the documented limits."""
    try:
        page = int(request.args.get("page", 1))
    except (TypeError, ValueError):
        raise ApiError("INVALID_PAGINATION", "page 必须是正整数", 400)
    try:
        page_size = int(request.args.get("page_size", 20))
    except (TypeError, ValueError):
        raise ApiError("INVALID_PAGINATION", "page_size 必须是正整数", 400)
    if page < 1 or page_size < 1:
        raise ApiError("INVALID_PAGINATION", "page 和 page_size 必须是正整数", 400)
    # Prevent absurd OFFSET values from reaching the database and overflowing its
    # 64-bit integer binding.
    if page > 100000:
        raise ApiError("INVALID_PAGINATION", "page 不能超过 100000", 400)
    return page, min(page_size, 100)


def clean_password(value) -> str:
    if not isinstance(value, str):
        raise ApiError("VALIDATION_ERROR", "密码必须是字符串", 400)
    min_len = current_app.config["PASSWORD_MIN_LENGTH"]
    if len(value) < min_len:
        raise ApiError("VALIDATION_ERROR", f"密码长度至少 {min_len} 位", 400)
    if len(value) > 128:
        raise ApiError("VALIDATION_ERROR", "密码长度不能超过 128 位", 400)
    return value


def paginated(items, page: int, page_size: int, total: int) -> dict:
    pages = (total + page_size - 1) // page_size if total else 0
    return {
        "items": items,
        "pagination": {
            "page": page,
            "page_size": page_size,
            "total": total,
            "pages": pages,
        },
    }


# ---------------------------------------------------------------------------
# Field validation helpers
# ---------------------------------------------------------------------------

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")


def clean_text(value, name: str, min_len: int, max_len: int) -> str:
    if not isinstance(value, str):
        raise ApiError("VALIDATION_ERROR", f"{name} 必须是字符串", 400)
    value = value.strip()
    if len(value) < min_len:
        raise ApiError("VALIDATION_ERROR", f"{name}不能为空" if min_len else f"{name}不合法", 400)
    if len(value) > max_len:
        raise ApiError("VALIDATION_ERROR", f"{name}长度不能超过 {max_len} 个字符", 400)
    return value
