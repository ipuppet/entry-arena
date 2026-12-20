"""PDF table extraction for question-bank imports.

Copied from ``Tools/pdf_table_extractor.py`` and trimmed to in-memory parsing
(no pandas / Excel export).  The column boundaries below match the fixed
7-column table layout the original script was written for; a different PDF
layout needs ``X_BOUNDS`` adjusted.

Security notes:
- The file is opened as a PDF only (``filetype="pdf"``); no other format is
  guessed from the content.
- Embedded PDF JavaScript, launch actions, form fields and attachments are
  never executed, resolved or extracted by this module.
- Page and row counts are bounded so a crafted document cannot force an
  unbounded amount of work.  The caller runs this in an isolated subprocess
  with CPU/memory limits and a wall-clock timeout.
"""

from __future__ import annotations

from pathlib import Path

import pymupdf

# 当前 PDF 的固定列边界
# 如果以后处理其他格式的 PDF，只需要调整这里
X_BOUNDS = [
    56.64,
    85.92,
    178.92,
    288.48,
    317.64,
    443.64,
    559.20,
    806.64,
]

MAX_PDF_PAGES = 100
MAX_PDF_ROWS = 1000


def _get_y_bounds(page):
    """获取页面表格的横向边界。"""
    bounds = []

    for drawing in page.get_drawings():
        rect = drawing["rect"]

        if (
            drawing["type"] == "s"
            and abs(rect.height) < 1.5
            and rect.width > 20
        ):
            bounds.append(round(rect.y0, 2))

    return sorted(set(bounds))


def _find_cell(cells, x0, x1):
    """根据文字中心点确定所属列。"""
    center = (x0 + x1) / 2

    for index in range(len(X_BOUNDS) - 1):
        if X_BOUNDS[index] <= center < X_BOUNDS[index + 1]:
            return index

    return None


def _join_words(words):
    """按照文字位置排序并组合单元格内容。"""
    if not words:
        return ""

    words.sort(key=lambda item: item[0])

    result = words[0][1]
    previous_x1 = words[0][2]

    for x0, text, x1 in words[1:]:
        # 根据文字之间的距离判断是否需要空格
        if x0 - previous_x1 > 2:
            result += " "

        result += text
        previous_x1 = x1

    return result.strip()


def _extract_page(page):
    """提取单页表格，返回二维列表。"""
    y_bounds = _get_y_bounds(page)

    if len(y_bounds) < 2:
        return []

    row_count = len(y_bounds) - 1
    col_count = len(X_BOUNDS) - 1

    # 每个单元格暂存文字及其坐标
    cells = [
        [[] for _ in range(col_count)]
        for _ in range(row_count)
    ]

    for word in page.get_text("words"):
        x0, y0, x1, y1, text = word[:5]

        col = _find_cell(cells, x0, x1)
        if col is None:
            continue

        center_y = (y0 + y1) / 2

        for row in range(row_count):
            if y_bounds[row] <= center_y < y_bounds[row + 1]:
                cells[row][col].append((x0, text, x1))
                break

    # 组合单元格文字
    return [
        [_join_words(cell) for cell in row]
        for row in cells
    ]


def _normalize_row(row):
    """用于判断两行是否相同。"""
    return tuple(str(value).strip() for value in row)


def _unique_headers(headers):
    """确保 Excel 列名不为空且不重复。"""
    result = []
    used = set()

    for index, header in enumerate(headers):
        name = str(header).strip() or f"列{index + 1}"

        original = name
        suffix = 2

        while name in used:
            name = f"{original}_{suffix}"
            suffix += 1

        used.add(name)
        result.append(name)

    return result


def extract_pdf_tables(
    pdf_path,
    *,
    max_pages: int = MAX_PDF_PAGES,
    max_rows: int = MAX_PDF_ROWS,
):
    """
    提取 PDF 中所有页面的表格。

    参数：
        pdf_path: PDF 文件路径
        max_pages: 允许的最大页数
        max_rows: 允许的最大数据行数（不含表头）

    返回：
        headers: 表头列表
        rows: 所有数据行
    """
    pdf_path = Path(pdf_path)

    if not pdf_path.exists():
        raise FileNotFoundError("找不到 PDF 文件")

    all_rows = []

    with pymupdf.open(pdf_path, filetype="pdf") as doc:
        if doc.needs_pass:
            raise ValueError("PDF 已加密，无法解析")
        if doc.page_count > max_pages:
            raise ValueError(f"PDF 页数不能超过 {max_pages} 页")
        for page in doc:
            page_rows = _extract_page(page)
            all_rows.extend(page_rows)
            if len(all_rows) > max_rows + 1:
                raise ValueError(f"PDF 表格最多支持 {max_rows} 道题")

    if not all_rows:
        raise ValueError("没有识别到表格内容")

    headers = _unique_headers(all_rows[0])

    # 跳过后续页面重复的表头
    data_rows = []

    for row in all_rows[1:]:
        if _normalize_row(row) == _normalize_row(headers):
            continue

        data_rows.append(row)
        if len(data_rows) > max_rows:
            raise ValueError(f"PDF 表格最多支持 {max_rows} 道题")

    return headers, data_rows
