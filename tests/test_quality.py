import json
import sqlite3
from contextlib import closing
from pathlib import Path
from zipfile import ZipFile

import pytest
from typer.testing import CliRunner

from metax.cli import app
from metax.models import Config, FileResult, MetadataValue, RawResult, Status
from metax.patterns import detect
from metax.quality import normalize_date, validate


@pytest.mark.parametrize(
    ("raw", "source", "expected"),
    [
        ("D:20260314092200+05'00'", "pdf_info", "2026-03-14T09:22:00+05:00"),
        ("D:202603", "pdf_info", "2026-03"),
        ("D:2026031409", "pdf_info", "2026-03-14T09"),
        ("2026:03:14 09:22:00", "exif_datetime_original", "2026-03-14T09:22:00"),
        ("2026-03-14", "office_core", "2026-03-14"),
        ("Sat, 14 Mar 2026 09:22:00 -0000", "email_header", "2026-03-14T09:22:00"),
    ],
)
def test_source_dates(raw: str, source: str, expected: str) -> None:
    assert normalize_date(raw, source) == expected


@pytest.mark.parametrize(
    ("raw", "source"),
    [
        ("D:20260230", "pdf_info"),
        ("D:202613", "pdf_info"),
        ("D:20260314Z", "pdf_info"),
        ("D:20260314092200+05'99'", "pdf_info"),
        ("2026:00:00 09:00:00", "exif_datetime_original"),
        ("01/02/2026", "office_core"),
        ("1800-01-02", "office_core"),
    ],
)
def test_bad_dates(raw: str, source: str) -> None:
    with pytest.raises(ValueError):
        normalize_date(raw, source)


def test_native_validation_preserves_raw_and_flags_conflicts() -> None:
    result = RawResult(
        extractor_name="fixture",
        extractor_version="1",
        fields=[
            MetadataValue(field="title", raw="  First   title ", source="a"),
            MetadataValue(field="title", raw="Second title", source="b"),
            MetadataValue(field="title", raw="First title", source="c"),
            MetadataValue(field="created_at", raw="2026-01-01T12:00:00Z", source="a"),
            MetadataValue(
                field="created_at", raw="2026-01-01T13:00:00+01:00", source="b"
            ),
            MetadataValue(field="orientation", raw=9, source="exif"),
            MetadataValue(field="word_count", raw="12", source="office_extended"),
            MetadataValue(field="language", raw="EN-us", source="html"),
            MetadataValue(
                field="gps", raw={"latitude": ["42", "30", "0"]}, source="exif"
            ),
            MetadataValue(
                field="gps", raw={"longitude": ["999", "0", "0"]}, source="exif"
            ),
        ],
    )
    validate(result)
    assert result.fields[0].raw == "  First   title "
    assert result.fields[0].value == "First title"
    assert result.fields[5].value is None
    assert result.fields[6].value == 12
    assert result.fields[7].value == "en-us"
    assert result.fields[8].value == {"latitude": 42.5}
    assert result.fields[9].value is None
    assert result.warnings == [
        "Invalid orientation from exif",
        "Invalid gps from exif",
        "Conflicting values for title",
    ]
    assert "modified_at" in result.missing_fields
    assert "created_at" not in result.missing_fields
    assert result.quality_version == "1"


def test_patterns_keep_currency_literal_and_source() -> None:
    result = RawResult(extractor_name="fixture", extractor_version="1")
    detect(
        "Pay USD 1,204.50 or $9.00 on 2026-03-14. "
        "Contact Me@Example.test, (202) 555-0145 or +44 20 7946 0958. "
        "See (https://example.test/path?q=2026-01-02). "
        "Invalid: 2026-02-30. Duplicate: Me@Example.test.",
        "tesseract",
        result,
        Config(),
        3,
    )
    assert [(x.field, x.raw, x.value) for x in result.fields] == [
        ("amounts", "USD 1,204.50", {"currency": "USD", "amount": "1204.50"}),
        ("amounts", "$9.00", {"currency": "$", "amount": "9.00"}),
        ("dates", "2026-03-14", "2026-03-14"),
        ("emails", "Me@Example.test", "Me@example.test"),
        ("phone_numbers", "(202) 555-0145", "2025550145"),
        ("phone_numbers", "+44 20 7946 0958", "+442079460958"),
        (
            "urls",
            "https://example.test/path?q=2026-01-02",
            "https://example.test/path?q=2026-01-02",
        ),
        ("dates", "2026-02-30", None),
    ]
    assert all(
        x.source == "tesseract" and x.page_number == 3 and x.confidence is None
        for x in result.fields
    )
    assert result.warnings == ["Invalid dates from tesseract"]


def test_unencodable_url_is_skipped_and_other_fields_survive() -> None:
    result = RawResult(extractor_name="fixture", extractor_version="1")
    detect(
        "https://example.test/\ud800 next@example.test", "json_string", result, Config()
    )
    assert result.warnings == ["Unencodable urls from json_string"]
    assert [field.raw for field in result.fields] == ["next@example.test"]


def load(db: Path) -> dict[str, FileResult]:
    with closing(sqlite3.connect(db)) as connection:
        records = [
            FileResult.model_validate_json(payload)
            for (payload,) in connection.execute("SELECT observation_json FROM files")
        ]
    return {record.filename: record for record in records}


def test_scan_stores_normalized_native_and_detected_values(tmp_path: Path) -> None:
    (tmp_path / "metadata.html").write_text(
        "<html lang='EN-US'><head><title> First </title><title>Second</title></head>"
        "<body>Contact A@Example.test<script>secret@example.test</script></body></html>",
        encoding="utf-8",
    )
    (tmp_path / "mail.eml").write_bytes(
        b"From: Fixture <fixture@example.test>\r\nSubject: =?utf-8?q?Local_test?=\r\n"
        b"Date: Sat, 14 Mar 2026 09:22:00 -0000\r\n\r\nBill: GBP 25.00\r\n"
    )
    (tmp_path / "fields.json").write_text(
        json.dumps({"ignored@example.test": "parsed@example.test"}), encoding="utf-8"
    )
    (tmp_path / "invalid.txt").write_text(
        "Invalid calendar date 2026-02-30.", encoding="utf-8"
    )
    office = tmp_path / "office.docx"
    with ZipFile(office, "w") as archive:
        archive.writestr(
            "[Content_Types].xml",
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-'
            'officedocument.wordprocessingml.document.main+xml"/></Types>',
        )
        archive.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>office@</w:t></w:r><w:r><w:t>example.test</w:t></w:r>"
            "</w:p></w:body></w:document>",
        )
    db = tmp_path / "out.sqlite3"
    scan = CliRunner().invoke(
        app, ["scan", str(tmp_path), "--db", str(db), "--ocr", "off"]
    )
    assert scan.exit_code == 0, scan.output
    assert "example.test" not in scan.output
    records = load(db)
    assert records["metadata.html"].status == Status.PARTIAL
    assert records["invalid.txt"].warnings == ["Invalid dates from text_content"]

    expected = {
        "metadata.html": ("emails", "A@example.test", "html_text"),
        "fields.json": ("emails", "parsed@example.test", "json_string"),
        "mail.eml": ("subject", "Local test", "email_header"),
        "office.docx": (
            "emails",
            "office@example.test",
            "office_content:word/document.xml",
        ),
    }
    for filename, entry in expected.items():
        extraction = records[filename].extraction
        assert extraction is not None
        assert any(
            (field.field, field.value, field.source) == entry
            for field in extraction.fields
        )
        assert all("secret@example.test" != field.raw for field in extraction.fields)
    mail = records["mail.eml"].extraction
    assert mail is not None
    assert any(
        field.field == "amounts" and field.source == "email_body"
        for field in mail.fields
    )


def test_detection_budget_is_reported(tmp_path: Path) -> None:
    source = tmp_path / "input.txt"
    source.write_text("a@example.test b@example.test c@example.test", encoding="utf-8")
    config = tmp_path / "config.json"
    db = tmp_path / "out.sqlite3"
    command = [
        "scan",
        str(source),
        "--config",
        str(config),
        "--db",
        str(db),
        "--ocr",
        "off",
    ]
    config.write_text('{"max_detected_fields": 1}', encoding="utf-8")
    assert CliRunner().invoke(app, command).exit_code == 0
    record = load(db)[source.name]
    assert record.status == Status.PARTIAL
    assert record.warnings == ["Rule-based detection reached its match limit"]
    config.write_text('{"max_detection_chars": 20}', encoding="utf-8")
    assert CliRunner().invoke(app, command).exit_code == 0
    record = load(db)[source.name]
    assert record.warnings == ["Rule-based detection reached its text limit"]
    assert record.extraction is not None
    assert [x.raw for x in record.extraction.fields if x.field == "emails"] == [
        "a@example.test"
    ]
