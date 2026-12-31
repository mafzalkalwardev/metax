import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import magic
from pytest import MonkeyPatch
from typer.testing import CliRunner

from metax.cli import app
from metax.models import Config, FileResult, Status
from metax.scanner import inspect_file

runner = CliRunner()


def test_scan_records_mixed_folder_and_preserves_ids(tmp_path: Path) -> None:
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    text = b"Local inventory test\n"
    (inputs / "wrong.pdf").write_bytes(text)
    (inputs / "huge.txt").write_bytes(b"x" * 101)
    (inputs / "empty").touch()
    (inputs / ".hidden.txt").write_bytes(text)
    (inputs / "~temporary.docx").write_bytes(text)
    config = tmp_path / "config.json"
    config.write_text('{"max_file_bytes": 100}', encoding="utf-8")
    db = inputs / "scan.sqlite3"
    command = ["scan", str(inputs), "--db", str(db), "--config", str(config)]

    first = runner.invoke(app, command)
    assert first.exit_code == 0, first.output
    assert first.output.strip() == "ok=1 partial=0 failed=1 unsupported=1"
    assert text.decode().strip() not in first.output

    with closing(sqlite3.connect(db)) as connection:
        rows = connection.execute(
            "SELECT id, observation_json FROM files ORDER BY path"
        ).fetchall()
        observations = {
            item.filename: item
            for _, payload in rows
            if (item := FileResult.model_validate_json(payload))
        }
        assert set(observations) == {"wrong.pdf", "huge.txt", "empty"}
        wrong = observations["wrong.pdf"]
        assert wrong.sha256 == hashlib.sha256(text).hexdigest()
        assert wrong.extension_mismatch is True
        assert wrong.mime_type == "text/plain"
        assert wrong.fs_modified_at is not None
        huge = observations["huge.txt"]
        assert huge.status == Status.FAILED
        assert huge.sha256 is None
        assert huge.errors == ["File exceeds configured size limit"]

        second = runner.invoke(app, command)
        assert second.exit_code == 0, second.output
        assert connection.execute("SELECT id FROM files ORDER BY path").fetchall() == [
            (file_id,) for file_id, _ in rows
        ]
        runs = connection.execute(
            "SELECT config_json, finished_at FROM runs"
        ).fetchall()
        assert len(runs) == 2
        assert all(
            json.loads(settings)["max_file_bytes"] == 100 for settings, _ in runs
        )
        assert all(finished for _, finished in runs)


def test_detector_error_is_recorded_without_private_exception_text(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    bad = tmp_path / "a.txt"
    bad.write_text("test", encoding="utf-8")
    good = tmp_path / "b.txt"
    good.write_text("good file\n", encoding="utf-8")
    original = magic.Magic.from_buffer

    def fail_for_bad(self: magic.Magic, sample: bytes) -> str:
        if sample == b"test":
            raise RuntimeError("private detail")
        return original(self, sample)

    monkeypatch.setattr(magic.Magic, "from_buffer", fail_for_bad)
    db = tmp_path / "test.sqlite3"
    result = runner.invoke(app, ["scan", str(tmp_path), "--db", str(db)])
    assert result.exit_code == 0, result.output
    assert "private detail" not in result.output
    with closing(sqlite3.connect(db)) as connection:
        failed, good_row = connection.execute(
            "SELECT observation_json FROM files ORDER BY path"
        ).fetchall()
    assert FileResult.model_validate_json(failed[0]).errors == [
        "File inspection failed (RuntimeError)"
    ]
    assert FileResult.model_validate_json(good_row[0]).status == Status.OK


def test_missing_file_is_a_failed_observation(tmp_path: Path) -> None:
    result = inspect_file(tmp_path / "missing", Config(), magic.Magic(mime=True))
    assert result.status == Status.FAILED
    assert "FileNotFoundError" in result.errors[0]
    assert result.sha256 is None


def test_invalid_config_and_missing_root_exit_without_database(tmp_path: Path) -> None:
    db = tmp_path / "test.sqlite3"
    config = tmp_path / "config.json"
    config.write_text('{"max_file_bytes": 0}', encoding="utf-8")
    command = ["scan", str(tmp_path), "--db", str(db)]
    assert runner.invoke(app, [*command, "--config", str(config)]).exit_code == 2
    assert (
        runner.invoke(
            app, ["scan", str(tmp_path / "missing"), "--db", str(db)]
        ).exit_code
        == 2
    )
    assert not db.exists()


def test_input_cannot_be_used_as_database(tmp_path: Path) -> None:
    path = tmp_path / "document.txt"
    path.write_text("test", encoding="utf-8")
    result = runner.invoke(app, ["scan", str(path), "--db", str(path)])
    assert result.exit_code == 2
    assert path.read_text(encoding="utf-8") == "test"


def test_pdf_signature_overrides_extension(tmp_path: Path) -> None:
    path = tmp_path / "document.txt"
    path.write_bytes(b"%PDF-1.7\n%%EOF\n")
    result = inspect_file(path, Config(), magic.Magic(mime=True))
    assert result.status == Status.OK
    assert result.mime_type == "application/pdf"
    assert result.extension_mismatch is True
