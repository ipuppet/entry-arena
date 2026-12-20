"""Tests for question-bank PDF / Excel import."""

from __future__ import annotations

import io
import zipfile

import pymupdf
import pytest
from openpyxl import Workbook

from app.extensions import db
from app.models.bank import QuestionBank
from app.services.bank_import.parsers import FileParseError, _inspect_xlsx_zip
from app.services.bank_import.pdf_table_extractor import X_BOUNDS
from tests.conftest import login_as


def make_xlsx_bytes(rows, *, sheet_title="Sheet1") -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = sheet_title
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    workbook.close()
    return buffer.getvalue()


def make_pdf_bytes(pages) -> bytes:
    """Build a PDF matching the fixed 7-column table template."""
    doc = pymupdf.open()
    for table in pages:
        page = doc.new_page(width=842, height=595)
        ys = [40 + i * 30 for i in range(len(table) + 1)]
        for y in ys:
            page.draw_line((X_BOUNDS[0], y), (X_BOUNDS[-1], y), width=0.5)
        for row_index, row in enumerate(table):
            y = ys[row_index] + 18
            for col_index, value in enumerate(row):
                page.insert_text(
                    (X_BOUNDS[col_index] + 3, y), str(value), fontsize=8
                )
    data = doc.tobytes()
    doc.close()
    return data


def upload(client, data: bytes, filename: str):
    return client.post(
        "/api/banks/import",
        data={"file": (io.BytesIO(data), filename)},
        content_type="multipart/form-data",
    )


@pytest.fixture
def logged_in(app, make_user, tmp_path):
    make_user("alice")
    client = login_as(app, "alice")
    app.config["BANK_IMPORT_TEMP_DIR"] = str(tmp_path / "import-tmp")
    return client


def test_import_requires_login(app):
    response = upload(app.test_client(), make_xlsx_bytes([["A"], ["1"]]), "q.xlsx")
    assert response.status_code == 401
    assert response.get_json()["error"]["code"] == "UNAUTHORIZED"


def test_import_requires_file_field(logged_in):
    response = logged_in.post("/api/banks/import", data={}, content_type="multipart/form-data")
    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "FILE_REQUIRED"


def test_import_xlsx_validates_and_does_not_persist(app, logged_in, tmp_path):
    data = make_xlsx_bytes(
        [
            ["No", "Question", "", "answer", "Answer"],
            [1, "1+1", "math", "2", "x"],
            [2, "Capital\nof France", "geo", "Paris", "y"],
        ]
    )
    response = upload(logged_in, data, "questions.xlsx")
    assert response.status_code == 200, response.get_json()
    body = response.get_json()
    assert body["format"] == "xlsx"
    assert body["row_count"] == 2
    # Empty headers are filled in; duplicate headers are made unique.
    assert [column["header"] for column in body["columns"]] == [
        "No",
        "Question",
        "列3",
        "answer",
        "Answer_2",
    ]
    assert all(column["key"] for column in body["columns"])
    # Numeric cells become strings, embedded newlines become spaces.
    assert body["questions"][0]["values"] == ["1", "1+1", "math", "2", "x"]
    assert body["questions"][1]["values"] == ["2", "Capital of France", "geo", "Paris", "y"]

    # The import endpoint never touches the database ...
    with app.app_context():
        assert db.session.query(QuestionBank).count() == 0
    # ... and always removes the temporary upload.
    temp_dir = tmp_path / "import-tmp"
    assert list(temp_dir.iterdir()) == []

    # The returned rows can be saved through the normal bank endpoints.
    created = logged_in.post(
        "/api/banks",
        json={
            "name": "导入题库",
            "visibility": "private",
            "columns": body["columns"],
        },
    )
    assert created.status_code == 201, created.get_json()
    bank = created.get_json()["bank"]
    saved = logged_in.put(
        f"/api/banks/{bank['uuid']}/questions",
        json={"columns": body["columns"], "questions": body["questions"]},
    )
    assert saved.status_code == 200, saved.get_json()
    assert saved.get_json()["bank"]["question_count"] == 2


def test_import_pdf_uses_copied_extractor(app, logged_in, tmp_path):
    header = ["No", "Q", "A", "B", "C", "D", "Ans"]
    page_one = [
        header,
        ["1", "Q1", "A", "B", "C", "D", "A"],
        ["2", "Q2", "A", "B", "C", "D", "B"],
    ]
    # A repeated header on the next page must be skipped.
    page_two = [header, ["3", "Q3", "A", "B", "C", "D", "C"]]
    response = upload(logged_in, make_pdf_bytes([page_one, page_two]), "questions.pdf")
    assert response.status_code == 200, response.get_json()
    body = response.get_json()
    assert body["format"] == "pdf"
    assert body["row_count"] == 3
    assert [column["header"] for column in body["columns"]] == header
    assert [q["values"] for q in body["questions"]] == [
        ["1", "Q1", "A", "B", "C", "D", "A"],
        ["2", "Q2", "A", "B", "C", "D", "B"],
        ["3", "Q3", "A", "B", "C", "D", "C"],
    ]
    assert list((tmp_path / "import-tmp").iterdir()) == []


def test_import_pdf_ignores_embedded_javascript_and_attachments(logged_in, tmp_path):
    data = bytearray(make_pdf_bytes([[["No", "Q", "A", "B", "C", "D", "Ans"], ["1", "Q1", "A", "B", "C", "D", "A"]]]))
    doc = pymupdf.open(stream=bytes(data), filetype="pdf")
    catalog = doc.pdf_catalog()
    doc.xref_set_key(
        catalog, "OpenAction", "<< /S /JavaScript /JS (app.alert('pwned')) >>"
    )
    doc.embfile_add("payload.py", b"raise SystemExit(1)")
    data = doc.tobytes()
    doc.close()

    response = upload(logged_in, data, "with-js.pdf")
    assert response.status_code == 200, response.get_json()
    assert response.get_json()["row_count"] == 1
    assert list((tmp_path / "import-tmp").iterdir()) == []


def test_import_rejects_unsupported_and_mismatched_files(logged_in, tmp_path):
    xlsx = make_xlsx_bytes([["A"], ["1"]])

    response = upload(logged_in, xlsx, "notes.txt")
    assert response.status_code == 415
    assert response.get_json()["error"]["code"] == "UNSUPPORTED_FILE_TYPE"

    response = upload(logged_in, xlsx, "renamed.pdf")
    assert response.status_code == 415
    assert "不匹配" in response.get_json()["error"]["message"]

    response = upload(logged_in, make_pdf_bytes([[["A"], ["1"]]]), "renamed.xlsx")
    assert response.status_code == 415

    response = upload(logged_in, b"not a real file", "fake.pdf")
    assert response.status_code == 415

    response = upload(logged_in, b"", "empty.xlsx")
    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "EMPTY_FILE"

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("hello.txt", "not an excel workbook")
    response = upload(logged_in, buffer.getvalue(), "notxlsx.xlsx")
    assert response.status_code == 415
    assert response.get_json()["error"]["code"] == "UNSUPPORTED_FILE_TYPE"

    assert list((tmp_path / "import-tmp").iterdir()) == []


def test_import_enforces_size_limit(app, logged_in, tmp_path):
    app.config["BANK_IMPORT_MAX_BYTES"] = 1024
    payload = b"x" * 2048
    response = upload(logged_in, payload, "big.pdf")
    assert response.status_code == 413
    assert response.get_json()["error"]["code"] == "FILE_TOO_LARGE"
    assert list((tmp_path / "import-tmp").iterdir()) == []

    # Also rejects requests whose whole multipart body is above the cap before
    # the form parser has to read it.
    response = upload(logged_in, payload * 100, "bigger.pdf")
    assert response.status_code == 413

    assert app.config["BANK_IMPORT_MAX_BYTES"] == 1024  # test override only


def test_default_import_limit_is_ten_megabytes(app):
    assert app.config["BANK_IMPORT_MAX_BYTES"] == 10 * 1024 * 1024


def test_import_validates_row_limits(logged_in):
    long_value = "x" * 121
    response = upload(
        logged_in, make_xlsx_bytes([["A", "B"], ["1", long_value]]), "long.xlsx"
    )
    assert response.status_code == 400
    assert "不能超过 120 个字符" in response.get_json()["error"]["message"]

    too_many_columns = [f"C{i}" for i in range(13)]
    response = upload(
        logged_in,
        make_xlsx_bytes([too_many_columns, [str(i) for i in range(13)]]),
        "wide.xlsx",
    )
    assert response.status_code == 422
    assert "12 列" in response.get_json()["error"]["message"]

    rows = [["A", "B"]] + [[str(i), "value"] for i in range(1001)]
    response = upload(logged_in, make_xlsx_bytes(rows), "many.xlsx")
    assert response.status_code == 422
    assert "1000" in response.get_json()["error"]["message"]

    response = upload(logged_in, make_xlsx_bytes([["A", "B"]]), "header-only.xlsx")
    assert response.status_code == 422
    assert response.get_json()["error"]["message"]

    response = upload(logged_in, make_xlsx_bytes([[None, None]]), "blank.xlsx")
    assert response.status_code == 422


def test_import_empty_cell_is_rejected(logged_in):
    response = upload(
        logged_in, make_xlsx_bytes([["A", "B"], ["1", None]]), "blank-cell.xlsx"
    )
    assert response.status_code == 400
    assert "第 1 题第 2 列不能为空" in response.get_json()["error"]["message"]


def test_import_pdf_without_table_is_rejected(logged_in, tmp_path):
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "just some text")
    data = doc.tobytes()
    doc.close()
    response = upload(logged_in, data, "plain.pdf")
    assert response.status_code == 422
    assert response.get_json()["error"]["message"] == "没有识别到表格内容"
    assert list((tmp_path / "import-tmp").iterdir()) == []


def test_import_rate_limit(app, logged_in):
    app.config["BANK_IMPORT_LIMIT"] = 2
    data = make_xlsx_bytes([["A"], ["1"]])
    assert upload(logged_in, data, "a.xlsx").status_code == 200
    assert upload(logged_in, data, "a.xlsx").status_code == 200
    limited = upload(logged_in, data, "a.xlsx")
    assert limited.status_code == 429
    assert limited.get_json()["error"]["code"] == "RATE_LIMITED"
    assert limited.headers.get("Retry-After")


def test_zip_bomb_is_rejected_before_openpyxl(tmp_path, monkeypatch):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "x")
        archive.writestr("xl/workbook.xml", "y")
        archive.writestr("xl/big.xml", b"0" * (2 * 1024 * 1024))
    path = tmp_path / "bomb.xlsx"
    path.write_bytes(buffer.getvalue())

    from app.services.bank_import import parsers as bank_import_parsers

    monkeypatch.setattr(bank_import_parsers, "MAX_ZIP_UNCOMPRESSED_BYTES", 1024)
    with pytest.raises(FileParseError) as exc:
        _inspect_xlsx_zip(path)
    assert "过大" in exc.value.message


def test_import_worker_timeout_is_reported(app, logged_in):
    """A parser that runs past its wall-clock limit is killed and reported."""
    app.config["BANK_IMPORT_TIMEOUT_SECONDS"] = 0.0001
    response = upload(logged_in, make_xlsx_bytes([["A"], ["1"]]), "a.xlsx")
    assert response.status_code == 422
    assert response.get_json()["error"]["code"] == "IMPORT_TIMEOUT"


def test_import_rate_limit_does_not_apply_to_manual_save(app, logged_in):
    # Guard against accidentally wiring the limiter into normal bank saving.
    app.config["BANK_IMPORT_LIMIT"] = 1
    created = logged_in.post(
        "/api/banks",
        json={
            "name": "手动题库",
            "visibility": "private",
            "columns": [{"header": "题目"}, {"header": "答案"}],
        },
    )
    assert created.status_code == 201
