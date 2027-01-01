from contextlib import closing
from pathlib import Path

import magic
import pytest
from typer.testing import CliRunner

from metax import pipeline
from metax.cli import app
from metax.models import Config, FileResult, Status
from metax.storage import finish_run, open_db, start_run

runner = CliRunner()


def test_duplicate_and_repeat_scan_use_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    (inputs / "a.txt").write_text("Shared synthetic content.")
    (inputs / "b.txt").write_text("Shared synthetic content.")
    db = tmp_path / "scan.sqlite3"
    args = ["scan", str(inputs), "--db", str(db), "--ocr", "off", "--workers", "2"]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    with closing(open_db(db)) as connection:
        assert connection.execute("SELECT COUNT(*) FROM results").fetchone() == (1,)
        assert connection.execute(
            "SELECT SUM(json_extract(observation_json, '$.reused')) FROM files"
        ).fetchone() == (1,)

    def unexpected(*args, **kwargs):
        pytest.fail("Cached observations must bypass extraction")

    monkeypatch.setattr(pipeline, "extract", unexpected)
    assert runner.invoke(app, args).exit_code == 0
    with closing(open_db(db)) as connection:
        assert connection.execute(
            "SELECT SUM(json_extract(observation_json, '$.reused')) FROM files"
        ).fetchone() == (2,)
        assert connection.execute("SELECT COUNT(*) FROM files").fetchone() == (2,)


def test_new_scan_resumes_committed_work_and_rechecks_changed_paths(
    tmp_path: Path,
) -> None:
    path = tmp_path / "file.txt"
    path.write_text("One version.")
    other = tmp_path / "second.txt"
    other.write_text("A separate file.")
    with closing(open_db(tmp_path / "db.sqlite3")) as connection:
        settings = Config(ocr="off")
        detector = magic.Magic(mime=True)
        interrupted = start_run(connection, settings.model_dump_json())
        with closing(
            pipeline.process(
                connection, interrupted, [path, other], settings, detector, 1
            )
        ) as scan:
            assert next(scan).status == Status.OK

        next_run = start_run(connection, settings.model_dump_json())
        first, second = pipeline.process(
            connection, next_run, [path, other], settings, detector, 2
        )
        finish_run(connection, next_run)
        assert first.reused and not second.reused
        assert connection.execute(
            "SELECT finished_at FROM runs WHERE id=?", (interrupted,)
        ).fetchone() == (None,)

        path.write_text("A newer version.")
        changed = next(
            pipeline.process(connection, next_run, [path], settings, detector, 1)
        )
        assert not changed.reused and changed.sha256 != first.sha256


def test_retry_targets_failed_paths(tmp_path: Path) -> None:
    source = tmp_path / "broken.pdf"
    source.write_bytes(b"%PDF-1.7\ninvalid\n")
    db = tmp_path / "scan.sqlite3"
    result = runner.invoke(app, ["scan", str(source), "--db", str(db), "--ocr", "off"])
    assert result.exit_code == 0 and "failed=1" in result.output
    source.write_text("Replaced with valid text.")
    result = runner.invoke(app, ["retry", "--failed", "--db", str(db)])
    assert result.exit_code == 0 and "ok=1" in result.output
    with closing(open_db(db)) as connection:
        row = connection.execute("SELECT id, observation_json FROM files").fetchone()
        assert row[0] == 1
        assert FileResult.model_validate_json(row[1]).status == Status.OK
