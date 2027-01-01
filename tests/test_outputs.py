import csv
import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from metax.cli import app
from metax.models import FileResult, MetadataValue, RawResult, Status
from metax.outputs import csv_cell, new_output
from metax.storage import open_db, start_run, store

runner = CliRunner()


def run(db: Path, *arguments: str, expected: int = 0) -> str:
    result = runner.invoke(app, [*arguments, "--db", str(db)])
    assert result.exit_code == expected, (result.output, result.exception)
    return result.output


@pytest.fixture
def inventory(tmp_path: Path) -> tuple[Path, FileResult, int]:
    db = tmp_path / "source #1.sqlite3"
    source = tmp_path / "private@example.test.txt"
    observation = FileResult(
        path=str(source),
        filename=source.name,
        sha256="a" * 64,
        status=Status.OK,
        size_bytes=32,
        extracted_at=datetime.now(UTC),
        warnings=["Warning private@example.test"],
        extraction=RawResult(
            extractor_name="fixture",
            extractor_version="1",
            missing_fields=["title"],
            fields=[
                MetadataValue(
                    field="subject",
                    raw='\t=HYPERLINK("https://example.test")',
                    value="<script>alert(1)</script> private@example.test",
                    source="<svg/onload=alert(1)>",
                ),
                MetadataValue(
                    field="gps",
                    raw={"latitude": 42.5, "longitude": -71.7},
                    value={"latitude": 42.5, "longitude": -71.7},
                    source="exif",
                ),
                MetadataValue(field="word_count", raw="12", value=12, source="counter"),
                MetadataValue(
                    field="ocr_text", raw="Call +44 20 7946 0958", source="tesseract"
                ),
            ],
        ),
    )
    with closing(open_db(db)) as connection:
        run_id = start_run(connection, "{}")
        store(connection, run_id, observation)
        store(
            connection,
            run_id,
            FileResult(
                path=str(tmp_path / "bad.txt"),
                filename="bad.txt",
                status=Status.FAILED,
                errors=["<img src=x onerror=alert(1)>"],
                extracted_at=datetime.now(UTC),
            ),
        )
        file_id = connection.execute(
            "SELECT id FROM files WHERE path = ?", (observation.path,)
        ).fetchone()[0]
    return db, observation, file_id


def test_json_correction_survives_rescan_and_becomes_stale_for_changed_bytes(
    inventory: tuple[Path, FileResult, int], tmp_path: Path
) -> None:
    db, observation, file_id = inventory
    assert (
        run(db, "correct", str(file_id), "title", "  Revised title ")
        == "Correction saved.\n"
    )
    run(db, "correct", str(file_id), "word_count", "24")
    old = tmp_path / "first.json"
    run(db, "export", "--format", "json", "--out", str(old))
    record = json.loads(old.read_text(encoding="utf-8"))[0]
    assert record["file_id"] == file_id
    assert record["observation"]["extraction"]["fields"][2]["value"] == 12
    assert [(x["field"], x["value"], x["applies"]) for x in record["corrections"]] == [
        ("title", "Revised title", True),
        ("word_count", 24, True),
    ]
    assert record["corrections"][0]["raw"] == "  Revised title "
    assert record["corrections"][0]["source"] == "manual"

    with closing(open_db(db)) as connection:
        store(connection, start_run(connection, "{}"), observation)
    same = tmp_path / "same.json"
    run(db, "export", "--format", "json", "--out", str(same))
    assert all(x["applies"] for x in json.loads(same.read_text())[0]["corrections"])

    with closing(open_db(db)) as connection:
        store(
            connection,
            start_run(connection, "{}"),
            observation.model_copy(update={"sha256": "b" * 64}),
        )
    run(db, "correct", str(file_id), "title", "Different revision")
    changed = tmp_path / "changed.json"
    run(db, "export", "--format", "json", "--out", str(changed))
    corrections = json.loads(changed.read_text())[0]["corrections"]
    assert {(item["value"], item["applies"]) for item in corrections} == {
        ("Revised title", False),
        (24, False),
        ("Different revision", True),
    }


@pytest.mark.parametrize("format_name", ["json", "csv"])
def test_redaction_excludes_private_text_from_all_export_layers(
    inventory: tuple[Path, FileResult, int], tmp_path: Path, format_name: str
) -> None:
    db, _, file_id = inventory
    run(db, "correct", str(file_id), "title", "hidden@example.test")
    run(db, "correct", str(file_id), "word_count", "24")
    out = tmp_path / f"redacted.{format_name}"
    run(db, "export", "--format", format_name, "--redact", "--out", str(out))
    text = out.read_text(encoding="utf-8")
    for secret in (
        "example.test",
        "42.5",
        "-71.7",
        "+44",
        "HYPERLINK",
        "<script>",
        "alert(1)",
        "a" * 64,
        "private",
        "tesseract",
    ):
        assert secret not in text
    if format_name == "json":
        row = json.loads(text)[0]
        assert row["numeric_metadata"] == {"word_count": [24]}
        assert row["warning_count"] == 1
        assert row["active_correction_count"] == 2
    else:
        row = next(csv.DictReader(text.splitlines()))
        assert json.loads(row["numeric_metadata"]) == {"word_count": [24]}


@pytest.mark.parametrize(
    "value",
    [
        "=SUM(A1)",
        " +cmd",
        "-3+2",
        "@SUM(A1)",
        "\ttext",
        "\rtext",
        "\ntext",
        "\ufeff\uff1devil",
    ],
)
def test_csv_formula_triggers_are_neutralized(value: str) -> None:
    assert csv_cell(value) == "'" + value


def test_csv_contains_original_and_manual_values_as_distinct_rows(
    inventory: tuple[Path, FileResult, int], tmp_path: Path
) -> None:
    db, _, file_id = inventory
    run(db, "correct", str(file_id), "subject", "=1+1")
    out = tmp_path / "results.csv"
    run(db, "export", "--format", "csv", "--out", str(out))
    with out.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    original = next(
        row
        for row in rows
        if row["field"] == "subject" and row["row_kind"] == "extracted"
    )
    correction = next(row for row in rows if row["row_kind"] == "correction")
    assert original["raw"].startswith("'\t=")
    assert original["effective"] == "False"
    assert correction["raw"] == correction["value"] == "'=1+1"
    assert correction["effective"] == "True"


def test_report_escapes_text_and_places_problem_records_first(
    inventory: tuple[Path, FileResult, int], tmp_path: Path
) -> None:
    db, _, file_id = inventory
    run(db, "correct", str(file_id), "title", "</td><iframe src=https://example.test>")
    out = tmp_path / "report.html"
    run(db, "report", "--out", str(out))
    html = out.read_text(encoding="utf-8")
    assert html.index("bad.txt") < html.index("private@example.test.txt")
    for tag in ("script", "img", "svg", "iframe"):
        assert f"<{tag}" not in html
        assert f"&lt;{tag}" in html
    assert "Manual corrections" in html and f'id="file-{file_id}"' in html
    assert "covered by corrections" in html
    assert "default-src 'none'" in html


def test_bad_corrections_and_destinations_are_handled(
    inventory: tuple[Path, FileResult, int], tmp_path: Path
) -> None:
    db, _, file_id = inventory
    assert "Unknown or non-correctable" in run(
        db, "correct", str(file_id), "sha256", "x", expected=2
    )
    assert "File ID does not exist" in run(
        db, "correct", "999", "title", "x", expected=2
    )
    assert "no content hash" in run(db, "correct", "2", "title", "x", expected=2)
    assert "Invalid value" in run(
        db,
        "correct",
        str(file_id),
        "created_at",
        "bad-private@example.test",
        expected=2,
    )
    missing = tmp_path / "missing.sqlite3"
    out = tmp_path / "report.html"
    run(missing, "report", "--out", str(out), expected=2)
    assert not missing.exists() and not out.exists()
    out.write_text("preserve me", encoding="utf-8")
    assert "already exists" in run(db, "report", "--out", str(out), expected=2)
    assert out.read_text(encoding="utf-8") == "preserve me"
    assert not list(tmp_path.glob(".metax-*.tmp"))


def test_output_is_not_published_after_failure(tmp_path: Path) -> None:
    out = tmp_path / "results.json"
    with pytest.raises(ValueError), new_output(out) as stream:
        stream.write("partial data")
        raise ValueError("fixture failure")
    assert not out.exists()
    assert not list(tmp_path.iterdir())


def test_legacy_database_can_be_read_and_corrected(
    inventory: tuple[Path, FileResult, int], tmp_path: Path
) -> None:
    db, _, file_id = inventory
    with closing(sqlite3.connect(db)) as connection:
        connection.execute("DROP TABLE corrections")
    out = tmp_path / "legacy.json"
    run(db, "export", "--format", "json", "--out", str(out))
    assert json.loads(out.read_text())[0]["corrections"] == []
    with closing(sqlite3.connect(db)) as connection:
        assert (
            connection.execute(
                "SELECT 1 FROM sqlite_schema WHERE name='corrections'"
            ).fetchone()
            is None
        )
    run(db, "correct", str(file_id), "title", "Added to old database")
    with closing(sqlite3.connect(db)) as connection:
        assert connection.execute("SELECT raw FROM corrections").fetchone() == (
            "Added to old database",
        )
