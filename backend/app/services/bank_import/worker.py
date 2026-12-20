"""Subprocess entry point for parsing untrusted uploads.

Usage: ``python -m app.services.bank_import.worker <pdf|xlsx> <path>``

The parent process applies a wall-clock timeout, discards stderr and deletes
the temporary file when the child exits.  This process lowers its own CPU,
address-space and file-size limits (where the platform supports it) so a
crafted document cannot exhaust server resources or write files.
"""

from __future__ import annotations

import json
import sys

MAX_CPU_SECONDS = 20
MAX_ADDRESS_SPACE_BYTES = 768 * 1024 * 1024


def _apply_resource_limits() -> None:
    try:
        import resource
    except ImportError:  # pragma: no cover - non-POSIX platform
        return

    limits = [
        (getattr(resource, "RLIMIT_CPU", None), (MAX_CPU_SECONDS, MAX_CPU_SECONDS)),
        (
            getattr(resource, "RLIMIT_AS", None),
            (MAX_ADDRESS_SPACE_BYTES, MAX_ADDRESS_SPACE_BYTES),
        ),
        # The parser has no reason to create files.
        (getattr(resource, "RLIMIT_FSIZE", None), (0, 0)),
        (getattr(resource, "RLIMIT_NOFILE", None), (64, 64)),
    ]
    for name, value in limits:
        if name is None:
            continue
        try:
            resource.setrlimit(name, value)
        except (ValueError, OSError):
            # Some sandboxes / kernels refuse individual limits; continue with
            # the remaining ones and rely on the parent timeout as backstop.
            pass


def _emit(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False))
    sys.stdout.flush()


def main(argv: list[str]) -> int:
    _apply_resource_limits()

    if len(argv) != 3:
        _emit({"ok": False, "code": "FILE_PARSE_FAILED", "message": "文件解析失败"})
        return 0

    file_format, path = argv[1], argv[2]
    try:
        from app.services.bank_import.parsers import parse_file

        headers, rows = parse_file(file_format, path)
    except ImportError:
        sys.stderr.write("import worker: parser dependency missing\n")
        _emit(
            {
                "ok": False,
                "code": "FILE_PARSE_FAILED",
                "message": "服务器解析组件不可用，请联系管理员",
            }
        )
        return 0
    except Exception as exc:  # includes FileParseError from the parser module
        code = getattr(exc, "code", "FILE_PARSE_FAILED")
        message = getattr(exc, "message", None)
        if not message:
            message = "文件解析失败，请确认文件为有效的 PDF 或 Excel 文件"
            sys.stderr.write(f"import worker failed: {type(exc).__name__}: {exc}\n")
        _emit({"ok": False, "code": code, "message": message})
        return 0

    _emit({"ok": True, "headers": headers, "rows": rows})
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
