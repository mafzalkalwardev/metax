import sqlite3
from contextlib import closing
from pathlib import Path
from shutil import which

import pytest
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from typer.testing import CliRunner

from metax.cli import app
from metax.models import Config, FileResult, OcrMode, RawResult, Status
from metax.ocr import recognize
from metax.ocr_render import prepare_ocr


@pytest.fixture
def scanned_image(tmp_path: Path) -> Path:
    image_path = tmp_path / "scan.png"
    font = ImageFont.load_default(size=50)
    with Image.new("RGB", (1400, 240), "white") as image:
        ImageDraw.Draw(image).text(
            (35, 75), "LOCAL SCANNED DOCUMENT 2026-03-14", fill="black", font=font
        )
        image.save(image_path)
        image.save(tmp_path / "scanned.pdf", resolution=150)
    return image_path


def mixed_pdf(tmp_path: Path) -> Path:
    path = tmp_path / "mixed.pdf"
    writer = PdfWriter()
    page = writer.add_blank_page(width=500, height=180)
    page[NameObject("/Resources")] = DictionaryObject(
        {
            NameObject("/Font"): DictionaryObject(
                {
                    NameObject("/F1"): DictionaryObject(
                        {
                            NameObject("/Type"): NameObject("/Font"),
                            NameObject("/Subtype"): NameObject("/Type1"),
                            NameObject("/BaseFont"): NameObject("/Helvetica"),
                        }
                    ),
                }
            ),
        }
    )
    contents = DecodedStreamObject()
    contents.set_data(
        b"BT /F1 24 Tf 20 85 Td (NATIVE EMBEDDED DOCUMENT TEXT 2026-03-13) Tj ET"
    )
    page.replace_contents(contents.flate_encode())
    writer.append(tmp_path / "scanned.pdf")
    writer.write(path)
    return path


def scan(path: Path, mode: str) -> FileResult:
    db = path.parent / "scan.sqlite3"
    command = CliRunner().invoke(
        app, ["scan", str(path), "--db", str(db), "--ocr", mode]
    )
    assert command.exit_code == 0, command.output
    assert "LOCAL SCANNED DOCUMENT" not in command.output
    with closing(sqlite3.connect(db)) as connection:
        (payload,) = connection.execute(
            "SELECT observation_json FROM files WHERE path = ?", (str(path),)
        ).fetchone()
    return FileResult.model_validate_json(payload)


@pytest.mark.skipif(which("tesseract") is None, reason="Local Tesseract required")
def test_real_ocr_for_image_and_mixed_pdf(scanned_image: Path) -> None:
    image = scan(scanned_image, "auto")
    assert image.status == Status.OK and image.extraction is not None
    assert image.extraction.ocr_version == "1"
    assert any(
        field.source == "tesseract"
        and isinstance(field.raw, str)
        and "LOCAL SCANNED DOCUMENT" in field.raw
        and field.page_number == 1
        for field in image.extraction.fields
    )
    pdf = scan(mixed_pdf(scanned_image.parent), "auto")
    assert pdf.status == Status.OK and pdf.extraction is not None
    assert [
        field.page_number
        for field in pdf.extraction.fields
        if field.field == "ocr_text"
    ] == [2]
    assert any(
        isinstance(field.raw, str) and "LOCAL SCANNED DOCUMENT" in field.raw
        for field in pdf.extraction.fields
    )

    detected_dates = [
        (field.raw, field.source, field.page_number)
        for field in pdf.extraction.fields
        if field.field == "dates"
    ]
    assert detected_dates == [
        ("2026-03-13", "pdf_text", 1),
        ("2026-03-14", "tesseract", 2),
    ]


def test_render_modes_and_limits(scanned_image: Path) -> None:
    root = scanned_image.parent
    source = mixed_pdf(root)
    result = RawResult(extractor_name="pdf", extractor_version="1")
    assert (
        prepare_ocr(source, root, "application/pdf", Config(ocr=OcrMode.OFF), result)
        == []
    )
    assert prepare_ocr(source, root, "application/pdf", Config(), result) == [2]
    assert prepare_ocr(
        source,
        root,
        "application/pdf",
        Config(ocr=OcrMode.FORCE, max_ocr_pages=1),
        result,
    ) == [1]
    assert result.warnings == ["OCR page limit reached"]
    result.warnings.clear()
    assert (
        prepare_ocr(
            source, root, "application/pdf", Config(max_image_pixels=100), result
        )
        == []
    )
    assert result.warnings == ["OCR page 2 exceeds pixel limit"]


def test_missing_engine_keeps_native_result(
    scanned_image: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", "")
    result = scan(scanned_image, "auto")
    assert result.status == Status.PARTIAL
    assert result.warnings == ["Local Tesseract executable is unavailable"]
    assert result.extraction is not None
    assert any(field.field == "width" for field in result.extraction.fields)
    assert scan(scanned_image, "off").status == Status.OK


def test_ocr_timeout_and_output_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from metax import ocr

    monkeypatch.setattr(ocr.shutil, "which", lambda _: "fixture-executable")
    result = RawResult(extractor_name="image", extractor_version="1")

    def timeout(*args: object, **kwargs: object) -> str:
        raise RuntimeError("Tesseract process timeout")

    monkeypatch.setattr(ocr.pytesseract, "image_to_string", timeout)
    recognize(tmp_path, [1, 2], Config(), result)
    assert result.warnings == ["OCR exceeded its time budget"]
    result.warnings.clear()
    monkeypatch.setattr(
        ocr.pytesseract, "image_to_string", lambda *args, **kwargs: "too long"
    )
    recognize(tmp_path, [1], Config(max_ocr_text_bytes=1), result)
    assert result.warnings == ["OCR output exceeds text byte limit"]
    assert not result.fields
