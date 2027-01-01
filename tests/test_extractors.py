import hashlib
import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import magic
import pytest
from PIL import Image
from pypdf import PdfWriter
from typer.testing import CliRunner

from metax import runner
from metax.cli import app
from metax.models import Config, FileResult, OcrMode, Status
from metax.scanner import inspect_file
from metax.worker import WorkerRequest, run

OFFICE = {
    "docx": ("word/document.xml", "wordprocessingml.document"),
    "xlsx": ("xl/workbook.xml", "spreadsheetml.sheet"),
    "pptx": ("ppt/presentation.xml", "presentationml.presentation"),
}


def make_pdf(path: Path, *, encrypted: bool = False) -> None:
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    writer.add_metadata({"/Title": "Fixture title", "/Author": "Fixture author"})
    if encrypted:
        writer.encrypt("test password")
    writer.write(path)


def make_office(path: Path, ext: str, *, internal_dtd: bool = False) -> None:
    part, content_type = OFFICE[ext]
    manifest = (
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        f'<Override PartName="/{part}" ContentType="application/vnd.openxmlformats-'
        f'officedocument.{content_type}.main+xml"/></Types>'
    )
    core = (
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/'
        'metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/">'
        "<dc:title>Office title</dc:title><dc:creator>Office author</dc:creator>"
        "</cp:coreProperties>"
    )
    if internal_dtd:
        core = '<!DOCTYPE core [<!ENTITY x "fixture">]>' + core
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", manifest)
        archive.writestr(part, "<document/>")
        archive.writestr("docProps/core.xml", core)
        archive.writestr(
            "docProps/app.xml",
            '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/'
            'extended-properties"><Words>12</Words></Properties>',
        )


def inspect(
    path: Path, mime_type: str | None = None, config: Config | None = None
) -> FileResult:
    if mime_type is None:
        settings = config or Config(ocr=OcrMode.OFF)
        result = inspect_file(path, settings, magic.Magic(mime=True))
        runner.extract_file(result, settings)
        return result
    result = FileResult(
        path=str(path),
        filename=path.name,
        extracted_at=datetime.now(UTC),
        mime_type=mime_type,
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        status=Status.OK,
    )
    runner.extract_file(result, config or Config(ocr=OcrMode.OFF))
    return result


def test_scan_extracts_and_persists_mixed_native_fields(tmp_path: Path) -> None:
    make_pdf(tmp_path / "report.pdf")
    make_office(tmp_path / "office.docx", "docx")
    with Image.new("RGB", (11, 7)) as image:
        exif = Image.Exif()
        exif[271] = "Fixture Camera"
        image.save(tmp_path / "photo.jpg", exif=exif)
    (tmp_path / "mail.eml").write_bytes(
        b"From: Fixture <nobody@example.test>\r\nSubject: Test mail\r\n\r\nBody"
    )
    (tmp_path / "plain.md").write_text("One two three.\n", encoding="utf-8")
    (tmp_path / "end.txt").write_text("Final file.\n", encoding="utf-8")
    make_pdf(tmp_path / "encrypted.pdf", encrypted=True)
    db = tmp_path / "results.sqlite3"

    result = CliRunner().invoke(
        app, ["scan", str(tmp_path), "--db", str(db), "--ocr", "off"]
    )
    assert result.exit_code == 0, result.output
    assert result.output.strip() == "ok=6 partial=0 failed=1 unsupported=0"
    assert "nobody@example.test" not in result.output
    with closing(sqlite3.connect(db)) as connection:
        records = [
            FileResult.model_validate_json(body)
            for (body,) in connection.execute("SELECT observation_json FROM files")
        ]
    by_name = {record.filename: record for record in records}
    expected = {
        "report.pdf": ("page_count", 1, "pdf_page_tree"),
        "office.docx": ("title", "Office title", "office_core"),
        "photo.jpg": ("camera_make", "Fixture Camera", "exif_ifd0"),
        "mail.eml": ("subject", "Test mail", "email_header"),
        "plain.md": ("word_count", 3, "text_word_count"),
        "end.txt": ("word_count", 2, "text_word_count"),
    }
    for filename, field in expected.items():
        extraction = by_name[filename].extraction
        assert extraction is not None
        assert extraction.extractor_version == "1"
        assert field in {
            (item.field, item.raw, item.source) for item in extraction.fields
        }
    assert by_name["encrypted.pdf"].errors == ["PDF is encrypted"]


@pytest.mark.parametrize("ext", OFFICE)
def test_office_mime_resolved_from_manifest(tmp_path: Path, ext: str) -> None:
    path = tmp_path / "office.txt"
    make_office(path, ext)
    result = inspect(path)
    assert result.status == Status.OK
    assert result.mime_type is not None and result.mime_type.endswith(OFFICE[ext][1])
    assert result.extension_mismatch is True


@pytest.mark.parametrize(
    ("format_name", "mime"),
    [
        ("JPEG", "image/jpeg"),
        ("PNG", "image/png"),
        ("TIFF", "image/tiff"),
        ("WEBP", "image/webp"),
    ],
)
def test_image_headers(tmp_path: Path, format_name: str, mime: str) -> None:
    path = tmp_path / "fixture"
    with Image.new("RGB", (20, 10)) as image:
        image.save(path, format=format_name)
    result = inspect(path)
    assert result.status == Status.OK
    assert result.extraction is not None
    assert {field.field: field.value for field in result.extraction.fields} == {
        "width": 20,
        "height": 10,
    }
    limited = inspect(path, mime, Config(max_image_pixels=199, ocr=OcrMode.OFF))
    assert limited.errors == ["Image exceeds pixel limit"]


@pytest.mark.parametrize(
    ("suffix", "content", "mime"),
    [
        ("txt", "naïve über\n", "text/plain"),
        ("md", "# Heading", "text/plain"),
        ("csv", "name,date\nsample,2026-01-01\n", "text/csv"),
        ("json", '{"name": "fixture"}', "application/json"),
        ("html", "<html lang='en'><title>A &amp; B</title></html>", "text/html"),
        ("eml", "Subject: A\n\n", "message/rfc822"),
    ],
)
def test_text_fixtures(tmp_path: Path, suffix: str, content: str, mime: str) -> None:
    path = tmp_path / f"fixture.{suffix}"
    path.write_text(content, encoding="utf-8")
    result = inspect(path)
    assert result.status == Status.OK
    if suffix != "csv":
        assert result.mime_type == mime
    assert result.extraction is not None
    if suffix == "csv":
        assert any(
            field.field == "row_count" and field.value == 2
            for field in result.extraction.fields
        )
    elif suffix == "html":
        assert any(
            field.field == "title" and field.raw == "A & B"
            for field in result.extraction.fields
        )


def test_limits_and_bad_inputs(tmp_path: Path) -> None:
    pdf = tmp_path / "limited.pdf"
    writer = PdfWriter()
    for _ in range(2):
        writer.add_blank_page(width=10, height=10)
    writer.write(pdf)
    assert inspect(pdf, "application/pdf", Config(max_pdf_pages=1)).errors == [
        "PDF exceeds page limit"
    ]
    pdf.write_bytes(b"%PDF-1.7\ninvalid\n")
    assert inspect(pdf, "application/pdf").status == Status.FAILED

    office = tmp_path / "limited.docx"
    make_office(office, "docx")
    for config, reason in (
        (Config(max_zip_members=1), "Office archive exceeds member limit"),
        (Config(max_zip_bytes=1), "Office archive exceeds decompressed size limit"),
        (Config(max_xml_bytes=1), "Office XML part exceeds size limit"),
    ):
        assert inspect(office, "application/zip", config).errors == [reason]
    make_office(office, "docx", internal_dtd=True)
    assert inspect(office, "application/zip").errors == [
        "Input could not be parsed (DTDForbidden)"
    ]

    text = tmp_path / "limited.txt"
    text.write_text("some text", encoding="utf-8")
    assert inspect(text, "text/plain", Config(max_text_bytes=1)).errors == [
        "Text exceeds parser byte limit"
    ]
    assert inspect(text, "text/plain", Config(max_parser_bytes=1)).errors == [
        "File exceeds parser byte limit"
    ]
    assert inspect(text, "application/json").errors == [
        "Invalid or excessively nested JSON"
    ]


def test_changed_input_digest_is_rejected(tmp_path: Path) -> None:
    source = tmp_path / "changed.txt"
    source.write_bytes(b"new bytes")
    request = WorkerRequest(
        path=source, sha256="0" * 64, mime_type="text/plain", config=Config()
    )
    assert run(request, tmp_path).extraction.errors == [
        "Input changed between inventory and extraction"
    ]


def test_timeout_kills_and_reaps_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "slow.txt"
    source.write_bytes(b"slow")
    monkeypatch.setattr(
        runner, "COMMAND", (sys.executable, "-c", "import time; time.sleep(60)")
    )
    original = subprocess.Popen
    children = []

    def track(*args, **kwargs):
        child = original(*args, **kwargs)
        children.append(child)
        return child

    monkeypatch.setattr(subprocess, "Popen", track)
    result = inspect(source, "text/plain", Config(worker_timeout_seconds=0.5))
    assert result.status == Status.FAILED
    assert result.errors == ["Extractor exceeded worker timeout"]
    assert len(children) == 1
    assert children[0].poll() is not None


def test_worker_crash_is_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "crash.txt"
    source.write_bytes(b"crash")
    monkeypatch.setattr(
        runner, "COMMAND", (sys.executable, "-c", "import os; os._exit(17)")
    )
    result = inspect(source, "text/plain")
    assert result.errors == ["Extractor process exited with code 17"]
    assert result.extraction is not None
    assert result.extraction.extractor_name == "text"
    assert json.loads(result.model_dump_json())["status"] == "failed"


def test_other_corrupt_formats_fail_with_reasons(tmp_path: Path) -> None:
    image = tmp_path / "bad.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\n")
    assert inspect(image, "image/png").errors
    archive = tmp_path / "bad.docx"
    archive.write_bytes(b"PK\x03\x04")
    assert inspect(archive, "application/zip").errors == [
        "Input could not be parsed (BadZipFile)"
    ]
    mail = tmp_path / "bad.eml"
    mail.write_text("No mail headers\n", encoding="utf-8")
    assert inspect(mail, "message/rfc822").errors == ["No recognized email headers"]
    mail.write_text("Subject: Test\n\nBody", encoding="utf-8")
    assert inspect(mail, "message/rfc822", Config(max_text_bytes=2)).errors == [
        "Email headers exceed parser byte limit"
    ]
    csv = tmp_path / "bad.csv"
    csv.write_text('header\n"unterminated\n', encoding="utf-8")
    assert inspect(csv, "text/csv").errors == [
        "Invalid CSV or field exceeds parser limit"
    ]
