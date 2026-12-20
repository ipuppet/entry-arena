"""Question-bank file import: bounded upload, isolated parsing, validation.

The upload is written to a private temporary directory, passed to a short-lived
worker process (see ``worker.py``) and removed in a ``finally`` block no matter
whether parsing succeeds.  Nothing is stored in the database here; the parsed
rows are returned to the client for preview and are persisted only when the
user saves the bank through the normal question endpoint.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path, PurePosixPath

from flask import current_app

from app.errors import ApiError
from app.services.bank_columns import (
    MAX_BANK_COLUMNS,
    MAX_COLUMN_HEADER_LENGTH,
    clean_columns,
    clean_question_values,
)

ALLOWED_EXTENSIONS = {".pdf": "pdf", ".xlsx": "xlsx", ".xlsm": "xlsx"}
MAX_IMPORT_ROWS = 1000
_CHUNK_SIZE = 64 * 1024
# app/services/bank_import/service.py -> backend/
_BACKEND_DIR = Path(__file__).resolve().parents[3]


def _file_extension(filename: str) -> str:
    # Browsers may send a full Windows path; only the suffix is used, and the
    # original name is never used as a filesystem path.
    base = PurePosixPath(filename.replace("\\", "/")).name
    return PurePosixPath(base).suffix.lower()


def too_large_error(max_bytes: int) -> ApiError:
    limit_mb = max_bytes / (1024 * 1024)
    if abs(limit_mb - round(limit_mb)) < 0.001:
        label = f"{int(round(limit_mb))}MB"
    else:
        label = f"{limit_mb:.1f}MB"
    return ApiError("FILE_TOO_LARGE", f"文件大小不能超过 {label}", 413)


def _write_upload(upload, temp_path: Path, *, max_bytes: int) -> int:
    """Stream the upload to disk, rejecting anything over ``max_bytes``."""
    total = 0
    try:
        upload.stream.seek(0)
    except (AttributeError, OSError):
        pass
    with temp_path.open("wb") as target:
        while True:
            chunk = upload.stream.read(_CHUNK_SIZE)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise too_large_error(max_bytes)
            target.write(chunk)
    if total == 0:
        raise ApiError("EMPTY_FILE", "文件为空，请重新选择", 400)
    return total


def _sniff_format(path: Path) -> str:
    """Identify the uploaded content from its bytes, not from its filename."""
    with path.open("rb") as handle:
        head = handle.read(1024)
    if b"%PDF-" in head:
        return "pdf"
    if head[:4] in (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"):
        return "xlsx"
    raise ApiError(
        "UNSUPPORTED_FILE_TYPE",
        "仅支持 PDF 或 Excel（.xlsx / .xlsm）文件",
        415,
    )


def _worker_env(temp_dir: Path) -> dict[str, str]:
    """A minimal environment: never hand server secrets to the parser."""
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "PYTHONPATH": str(_BACKEND_DIR),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONNOUSERSITE": "1",
        "HOME": str(temp_dir),
        "TMPDIR": str(temp_dir),
    }
    for key in ("LANG", "LC_ALL"):
        if os.environ.get(key):
            env[key] = os.environ[key]
    return env


def _kill_process(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (AttributeError, OSError, ProcessLookupError):
        try:
            proc.kill()
        except OSError:
            pass


def _run_worker(file_format: str, path: Path, *, timeout: float, temp_dir: Path):
    """Run the parser in a child process with a wall-clock limit."""
    try:
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "app.services.bank_import.worker",
                file_format,
                str(path),
            ],
            cwd=str(_BACKEND_DIR),
            env=_worker_env(temp_dir),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            shell=False,
            start_new_session=True,
        )
    except OSError as exc:  # pragma: no cover - deployment problem
        raise ApiError("IMPORT_UNAVAILABLE", "文件解析服务暂时不可用", 503) from exc

    try:
        stdout, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        _kill_process(proc)
        try:
            proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:  # pragma: no cover - unkillable child
            pass
        raise ApiError("IMPORT_TIMEOUT", "文件解析超时，请精简文件后重试", 422) from exc

    if not stdout:
        current_app.logger.warning("bank import worker returned no output")
        raise ApiError("FILE_PARSE_FAILED", "文件解析失败，请确认文件内容有效", 422)

    try:
        payload = json.loads(stdout.decode("utf-8", errors="replace"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        current_app.logger.warning("bank import worker returned invalid JSON")
        raise ApiError("FILE_PARSE_FAILED", "文件解析失败，请确认文件内容有效", 422) from exc

    if not isinstance(payload, dict):
        raise ApiError("FILE_PARSE_FAILED", "文件解析失败，请确认文件内容有效", 422)
    if not payload.get("ok"):
        code = payload.get("code") if isinstance(payload.get("code"), str) else ""
        message = payload.get("message")
        if not isinstance(message, str) or not message:
            message = "文件解析失败，请确认文件内容有效"
        if code == "UNSUPPORTED_FILE_TYPE":
            raise ApiError("UNSUPPORTED_FILE_TYPE", message, 415)
        raise ApiError("FILE_PARSE_FAILED", message, 422)

    headers = payload.get("headers")
    rows = payload.get("rows")
    if not isinstance(headers, list) or not isinstance(rows, list):
        raise ApiError("FILE_PARSE_FAILED", "文件解析失败，请确认文件内容有效", 422)
    return headers, rows


def _sanitize_headers(raw_headers: list, width: int) -> list[str]:
    """Fill empty headers and make duplicates unique (case-insensitively)."""
    if width < 1:
        raise ApiError("VALIDATION_ERROR", "文件中没有识别到表头", 400)
    if width > MAX_BANK_COLUMNS:
        raise ApiError(
            "VALIDATION_ERROR",
            f"列数不能超过 {MAX_BANK_COLUMNS} 列，请精简文件后重试",
            400,
        )

    result: list[str] = []
    used: set[str] = set()
    for index in range(width):
        raw = raw_headers[index] if index < len(raw_headers) else ""
        text = raw.strip() if isinstance(raw, str) else ""
        if not text:
            text = f"列{index + 1}"
        if len(text) > MAX_COLUMN_HEADER_LENGTH:
            raise ApiError(
                "VALIDATION_ERROR",
                f"第 {index + 1} 列表头不能超过 {MAX_COLUMN_HEADER_LENGTH} 个字符，"
                "请修改文件后重试",
                400,
            )
        base = text
        suffix = 2
        candidate = text
        while candidate.casefold() in used:
            suffix_text = f"_{suffix}"
            keep = MAX_COLUMN_HEADER_LENGTH - len(suffix_text)
            candidate = f"{base[:keep]}{suffix_text}"
            suffix += 1
        used.add(candidate.casefold())
        result.append(candidate)
    return result


def _validate_table(raw_headers: list, raw_rows: list):
    """Reuse the normal bank validators so imported data obeys the same rules."""
    width = len(raw_headers)
    headers = _sanitize_headers(raw_headers, width)
    columns = clean_columns([{"header": header} for header in headers])

    if not raw_rows:
        raise ApiError("VALIDATION_ERROR", "文件中没有题目数据", 400)
    if len(raw_rows) > MAX_IMPORT_ROWS:
        raise ApiError(
            "VALIDATION_ERROR",
            f"题目数量不能超过 {MAX_IMPORT_ROWS} 道，请精简文件后重试",
            400,
        )

    rows: list[list[str]] = []
    for seq, raw_row in enumerate(raw_rows, start=1):
        if not isinstance(raw_row, list) or len(raw_row) != width:
            raise ApiError(
                "VALIDATION_ERROR",
                f"第 {seq} 题需要 {width} 列，与表头列数不一致",
                400,
            )
        if not all(isinstance(cell, str) for cell in raw_row):
            raise ApiError("VALIDATION_ERROR", f"第 {seq} 题格式不合法", 400)
        rows.append(clean_question_values(list(raw_row), width, seq))

    return columns, rows


def parse_upload(upload, *, max_bytes: int | None = None, timeout: float | None = None):
    """Parse one uploaded PDF/Excel file and always remove its temp copy."""
    if upload is None or not upload.filename:
        raise ApiError("FILE_REQUIRED", "请选择要上传的文件", 400)

    if max_bytes is None:
        max_bytes = int(current_app.config["BANK_IMPORT_MAX_BYTES"])
    if timeout is None:
        timeout = float(current_app.config["BANK_IMPORT_TIMEOUT_SECONDS"])

    extension = _file_extension(upload.filename)
    expected_format = ALLOWED_EXTENSIONS.get(extension)
    if expected_format is None:
        raise ApiError(
            "UNSUPPORTED_FILE_TYPE",
            "仅支持 PDF 或 Excel（.xlsx / .xlsm）文件",
            415,
        )

    base_dir = current_app.config.get("BANK_IMPORT_TEMP_DIR")
    if base_dir:
        Path(base_dir).mkdir(parents=True, exist_ok=True)

    temp_dir = Path(
        tempfile.mkdtemp(
            prefix="bank-import-",
            dir=str(base_dir) if base_dir else None,
        )
    )
    # Server-chosen name (never the uploaded filename): openpyxl inspects the
    # extension, and the extension is already restricted to the allowlist.
    temp_path = temp_dir / f"upload{extension}"
    try:
        _write_upload(upload, temp_path, max_bytes=max_bytes)
        file_format = _sniff_format(temp_path)
        if file_format != expected_format:
            raise ApiError(
                "UNSUPPORTED_FILE_TYPE",
                "文件内容与扩展名不匹配，请上传有效的 PDF 或 Excel 文件",
                415,
            )

        raw_headers, raw_rows = _run_worker(
            file_format, temp_path, timeout=timeout, temp_dir=temp_dir
        )
        columns, rows = _validate_table(raw_headers, raw_rows)
    finally:
        # The uploaded bytes never outlive this request, even on failure.
        shutil.rmtree(temp_dir, ignore_errors=True)
        try:
            upload.close()
        except Exception:  # pragma: no cover - best-effort cleanup
            pass

    return {
        "format": file_format,
        "row_count": len(rows),
        "columns": columns,
        "questions": [{"values": values} for values in rows],
    }
