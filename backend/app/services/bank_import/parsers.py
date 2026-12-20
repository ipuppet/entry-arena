"""Pure parsers for uploaded question-bank files (PDF / Excel).

This module deliberately has no Flask dependency: it runs inside a short-lived
worker process with CPU/memory limits (see ``worker.py``) so a malformed
or malicious document cannot take down the web process or touch the database.

Nothing in the uploaded file is ever executed:

- Excel workbooks are opened with ``data_only=True`` (cached formula results,
  never formula evaluation), ``keep_links=False`` and ``keep_vba=False``.  The
  ZIP container is inspected before handing it to openpyxl to reject encrypted
  entries, oversized archives and zip bombs.
- PDF JavaScript, launch actions, form fields and attachments are never
  triggered; only page geometry and extracted text are read.
"""

from __future__ import annotations

import math
import re
import zipfile
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path

MAX_ROWS = 1000
MAX_COLUMNS = 12
MAX_CELL_LENGTH = 500  # hard cap before the API's finer 120-char validation
MAX_EXCEL_SCAN_ROWS = 5000
MAX_EXCEL_SHEETS = 30
MAX_EXCEL_BLANK_STREAK = 200
MAX_ZIP_ENTRIES = 2048
MAX_ZIP_UNCOMPRESSED_BYTES = 64 * 1024 * 1024
MAX_PDF_PAGES = 100


class FileParseError(Exception):
    """A user-facing parse failure; ``message`` is safe to show in the UI."""

    def __init__(self, message: str, code: str = "FILE_CONTENT_INVALID"):
        super().__init__(message)
        self.message = message
        self.code = code


_WHITESPACE_RE = re.compile(r"[\t\r\n]+")


def _normalize_text(value) -> str:
    """Collapse cell-breaking whitespace and trim, preserving inner spacing."""
    text = _WHITESPACE_RE.sub(" ", str(value)).strip()
    if len(text) > MAX_CELL_LENGTH:
        raise FileParseError("文件中存在超过 500 个字符的单元格，请精简后重试")
    return text


def _cell_text(value) -> str:
    """Convert an openpyxl cell value into a stable string without evaluation."""
    if value is None:
        return ""
    if isinstance(value, bool):
        text = "TRUE" if value else "FALSE"
    elif isinstance(value, int):
        text = str(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            return ""
        text = str(int(value)) if value.is_integer() else format(value, ".15g")
    elif isinstance(value, Decimal):
        text = format(value, "f")
    elif isinstance(value, datetime):
        text = value.isoformat(sep=" ")
    elif isinstance(value, (date, time)):
        text = value.isoformat()
    else:
        text = str(value)
    return _normalize_text(text)


def _inspect_xlsx_zip(path: Path) -> None:
    """Reject malformed, encrypted or resource-exhausting ZIP containers."""
    if not zipfile.is_zipfile(path):
        raise FileParseError("文件不是有效的 Excel（.xlsx）文件", "UNSUPPORTED_FILE_TYPE")
    try:
        with zipfile.ZipFile(path) as archive:
            total = 0
            names: set[str] = set()
            for index, info in enumerate(archive.infolist()):
                if index >= MAX_ZIP_ENTRIES:
                    raise FileParseError("Excel 文件内部条目过多，无法解析")
                if info.flag_bits & 0x1:
                    raise FileParseError("不支持加密的 Excel 文件")
                total += max(0, info.file_size)
                if total > MAX_ZIP_UNCOMPRESSED_BYTES:
                    raise FileParseError("Excel 文件解压后过大，无法解析")
                names.add(info.filename)
    except FileParseError:
        raise
    except (zipfile.BadZipFile, OSError, ValueError) as exc:
        raise FileParseError("Excel 文件已损坏或格式不正确") from exc
    if "[Content_Types].xml" not in names or "xl/workbook.xml" not in names:
        raise FileParseError("文件不是有效的 Excel（.xlsx）文件", "UNSUPPORTED_FILE_TYPE")


def _read_sheet(sheet):
    """Return (headers, rows) for the first non-empty sheet, else None."""
    header: list[str] | None = None
    raw_rows: list[list[str]] = []
    scanned = 0
    blank_streak = 0

    for row in sheet.iter_rows(values_only=True):
        scanned += 1
        if scanned > MAX_EXCEL_SCAN_ROWS:
            if header is None:
                return None
            break

        cells = [_cell_text(value) for value in row]
        while cells and cells[-1] == "":
            cells.pop()

        if not cells:
            if header is not None:
                blank_streak += 1
                if blank_streak > MAX_EXCEL_BLANK_STREAK:
                    break
            continue

        blank_streak = 0
        if header is None:
            header = cells
        else:
            raw_rows.append(cells)
            if len(raw_rows) > MAX_ROWS:
                raise FileParseError(f"题目数量超过 {MAX_ROWS} 道，请精简后重试")

    if header is None:
        return None

    width = max([len(header), *(len(item) for item in raw_rows)])
    if width > MAX_COLUMNS:
        raise FileParseError(f"列数超过 {MAX_COLUMNS} 列，请精简后重试")
    if not raw_rows:
        raise FileParseError("Excel 中只有表头，没有题目数据")

    headers = header + [""] * (width - len(header))
    rows = [item + [""] * (width - len(item)) for item in raw_rows]
    return headers, rows


def parse_xlsx(path: str | Path):
    _inspect_xlsx_zip(Path(path))

    # Imported lazily so a missing optional dependency is reported as a parse
    # failure by the worker instead of crashing the web process.
    from openpyxl import load_workbook

    try:
        workbook = load_workbook(
            filename=str(path),
            read_only=True,
            data_only=True,
            keep_links=False,
            keep_vba=False,
        )
    except FileParseError:
        raise
    except Exception as exc:  # openpyxl raises many different exception types
        raise FileParseError("Excel 文件已损坏或格式不正确") from exc

    try:
        for sheet in list(workbook.worksheets)[:MAX_EXCEL_SHEETS]:
            table = _read_sheet(sheet)
            if table is not None:
                return table
    finally:
        try:
            workbook.close()
        except Exception:  # pragma: no cover - best-effort cleanup
            pass

    raise FileParseError("Excel 中没有可导入的数据")


def parse_pdf(path: str | Path):
    from app.services.bank_import.pdf_table_extractor import extract_pdf_tables

    try:
        headers, rows = extract_pdf_tables(
            path, max_pages=MAX_PDF_PAGES, max_rows=MAX_ROWS
        )
    except FileNotFoundError as exc:
        raise FileParseError("上传的 PDF 文件不存在或已删除") from exc
    except ValueError as exc:
        raise FileParseError(str(exc)) from exc
    except Exception as exc:
        raise FileParseError("PDF 文件已损坏或格式不正确") from exc

    if not rows:
        raise FileParseError("PDF 中没有识别到题目数据")

    cleaned_headers = [_normalize_text(item) for item in headers]
    if len(cleaned_headers) > MAX_COLUMNS:
        raise FileParseError(f"列数超过 {MAX_COLUMNS} 列，请精简后重试")

    cleaned_rows: list[list[str]] = []
    for row in rows:
        cells = [_normalize_text(item) for item in row]
        if len(cells) != len(cleaned_headers):
            raise FileParseError("PDF 表格列数不一致，无法解析")
        cleaned_rows.append(cells)

    return cleaned_headers, cleaned_rows


def parse_file(file_format: str, path: str | Path):
    if file_format == "pdf":
        return parse_pdf(path)
    if file_format == "xlsx":
        return parse_xlsx(path)
    raise FileParseError("不支持的文件格式", "UNSUPPORTED_FILE_TYPE")
