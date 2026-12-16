"""Small shared helpers: UTC timestamps, JSON payload access, API errors."""

from __future__ import annotations

import re
import secrets
import math
from datetime import datetime, timezone

from flask import current_app, request


def utcnow() -> datetime:
    """Naive UTC datetime (SQLite has no timezone support)."""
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


class ApiError(Exception):
    """A business / validation error rendered as JSON."""

    def __init__(
        self, code: str, message: str, status: int = 400, details=None, retry_after=None
    ):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details
        self.retry_after = retry_after

    def to_dict(self):
        body = {"error": {"code": self.code, "message": self.message}}
        if self.details is not None:
            body["error"]["details"] = self.details
        return body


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


def get_pagination():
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
    # Prevent absurd OFFSET values from reaching SQLite and overflowing its
    # 64-bit integer binding.
    if page > 100000:
        raise ApiError("INVALID_PAGINATION", "page 不能超过 100000", 400)
    return page, min(page_size, 100)


def clean_password(value) -> str:
    if not isinstance(value, str):
        raise ApiError("VALIDATION_ERROR", "密码必须是字符串", 400)
    min_len = current_app.config.get("PASSWORD_MIN_LENGTH", 8)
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

# Question banks define their own columns. Every column has a stable machine
# key (used when selecting columns) and a human header.
MAX_BANK_COLUMNS = 12
MAX_COLUMN_HEADER_LENGTH = 20
MAX_QUESTION_VALUE_LENGTH = 120
COLUMN_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")


def field(data: dict, key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str):
        raise ApiError("VALIDATION_ERROR", f"缺少字段 {key}", 400)
    return value


def clean_text(value, name: str, min_len: int, max_len: int) -> str:
    if not isinstance(value, str):
        raise ApiError("VALIDATION_ERROR", f"{name} 必须是字符串", 400)
    value = value.strip()
    if len(value) < min_len:
        raise ApiError("VALIDATION_ERROR", f"{name}不能为空" if min_len else f"{name}不合法", 400)
    if len(value) > max_len:
        raise ApiError("VALIDATION_ERROR", f"{name}长度不能超过 {max_len} 个字符", 400)
    return value


def no_tab_newline(value: str) -> bool:
    return not any(char in value for char in "\t\r\n")


def clean_columns(raw) -> list[dict]:
    """Validate a bank layout and return fresh ``[{key, header}]`` dicts.

    A missing key is generated; supplied keys must be simple identifiers and
    unique.  Headers are trimmed, case-insensitively unique and single-line.
    """
    if not isinstance(raw, list):
        raise ApiError("VALIDATION_ERROR", "columns 必须是数组", 400)
    if not raw:
        raise ApiError("VALIDATION_ERROR", "题库至少需要 1 列", 400)
    if len(raw) > MAX_BANK_COLUMNS:
        raise ApiError("VALIDATION_ERROR", f"题库最多支持 {MAX_BANK_COLUMNS} 列", 400)

    columns: list[dict] = []
    seen_headers: set[str] = set()
    seen_keys: set[str] = set()
    for index, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            raise ApiError("VALIDATION_ERROR", f"第 {index} 列的格式不合法", 400)
        header = item.get("header")
        if not isinstance(header, str):
            raise ApiError("VALIDATION_ERROR", f"第 {index} 列缺少表头", 400)
        header = header.strip()
        if not header:
            raise ApiError("VALIDATION_ERROR", f"第 {index} 列表头不能为空", 400)
        if len(header) > MAX_COLUMN_HEADER_LENGTH:
            raise ApiError(
                "VALIDATION_ERROR",
                f"第 {index} 列表头不能超过 {MAX_COLUMN_HEADER_LENGTH} 个字符",
                400,
            )
        if not no_tab_newline(header):
            raise ApiError("VALIDATION_ERROR", f"第 {index} 列表头不能包含换行或制表符", 400)
        folded = header.casefold()
        if folded in seen_headers:
            raise ApiError("VALIDATION_ERROR", f"表头不能重复：{header}", 400)
        seen_headers.add(folded)

        key = item.get("key")
        if key is None or key == "":
            while True:
                key = f"col_{secrets.token_hex(4)}"
                if key not in seen_keys:
                    break
        else:
            if not isinstance(key, str) or not COLUMN_KEY_RE.fullmatch(key):
                raise ApiError("VALIDATION_ERROR", f"第 {index} 列的列标识不合法", 400)
            if key in seen_keys:
                raise ApiError("VALIDATION_ERROR", f"列标识不能重复：{key}", 400)
        seen_keys.add(key)
        columns.append({"key": key, "header": header})
    return columns


def resolve_columns(columns, raw_keys=None) -> list[dict]:
    """Pick the selected columns (default: all), preserving bank order."""
    available = [dict(column) for column in (columns or [])]
    if not available:
        raise ApiError("BANK_NOT_AVAILABLE", "题库尚未配置列", 409)
    if raw_keys is None:
        return available
    if not isinstance(raw_keys, list):
        raise ApiError("VALIDATION_ERROR", "column_keys 必须是数组", 400)
    if not raw_keys:
        raise ApiError("VALIDATION_ERROR", "至少选择 1 列", 400)
    available_keys = {column["key"] for column in available}
    seen: set[str] = set()
    for key in raw_keys:
        if not isinstance(key, str) or key not in available_keys:
            raise ApiError("VALIDATION_ERROR", "column_keys 包含不存在的列", 400)
        if key in seen:
            raise ApiError("VALIDATION_ERROR", "column_keys 不能重复", 400)
        seen.add(key)
    return [column for column in available if column["key"] in seen]


def clean_question_values(raw_values, column_count: int, seq: int) -> list[str]:
    """Validate one question row's cell values against the bank layout."""
    if not isinstance(raw_values, list):
        raise ApiError("VALIDATION_ERROR", f"第 {seq} 题的内容必须是数组", 400)
    if len(raw_values) != column_count:
        raise ApiError(
            "VALIDATION_ERROR",
            f"第 {seq} 题需要 {column_count} 列，实际提供了 {len(raw_values)} 列",
            400,
        )
    values: list[str] = []
    for index, value in enumerate(raw_values, start=1):
        if not isinstance(value, str):
            raise ApiError("VALIDATION_ERROR", f"第 {seq} 题第 {index} 列必须是字符串", 400)
        value = value.strip()
        if not value:
            raise ApiError("VALIDATION_ERROR", f"第 {seq} 题第 {index} 列不能为空", 400)
        if len(value) > MAX_QUESTION_VALUE_LENGTH:
            raise ApiError(
                "VALIDATION_ERROR",
                f"第 {seq} 题第 {index} 列不能超过 {MAX_QUESTION_VALUE_LENGTH} 个字符",
                400,
            )
        if not no_tab_newline(value):
            raise ApiError(
                "VALIDATION_ERROR", f"第 {seq} 题第 {index} 列不能包含换行或制表符", 400
            )
        values.append(value)
    return values
