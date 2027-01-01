import os
import sqlite3
from collections import Counter
from contextlib import closing
from enum import StrEnum
from pathlib import Path
from typing import Annotated

import magic
import typer
from pydantic import ValidationError

from metax.models import Config, OcrMode, Status
from metax.outputs import new_output, write_csv, write_json, write_report
from metax.pipeline import failed_paths, process
from metax.review import CorrectionError, open_existing, save_correction
from metax.scanner import discover
from metax.storage import finish_run, open_db, start_run

app = typer.Typer(no_args_is_help=True)


@app.callback()
def main() -> None:
    """Inventory and extract metadata from local files."""


@app.command()
def scan(
    path: Annotated[Path, typer.Argument(help="Input file or directory.")],
    db: Annotated[Path, typer.Option(help="SQLite destination.")] = Path(
        "metax.sqlite3"
    ),
    workers: Annotated[int, typer.Option(min=1, max=32)] = 1,
    ocr: Annotated[OcrMode | None, typer.Option(help="OCR mode.")] = None,
    config: Annotated[
        Path | None, typer.Option(help="Local JSON configuration.")
    ] = None,
) -> None:
    """Record file inventory and extract native metadata."""
    try:
        settings = (
            Config.model_validate_json(config.read_bytes()) if config else Config()
        )
    except (OSError, ValidationError):
        typer.echo("Cannot read scan configuration or validate its settings.", err=True)
        raise typer.Exit(2) from None

    if ocr is not None:
        settings.ocr = ocr

    root = Path(os.path.abspath(path))
    if not os.path.lexists(root):
        typer.echo("Input path does not exist or cannot be accessed.", err=True)
        raise typer.Exit(2)
    destination = db.resolve()
    excluded = {destination}
    excluded.update(
        Path(f"{destination}{suffix}") for suffix in ("-journal", "-shm", "-wal")
    )
    if root.resolve() in excluded:
        typer.echo("Input path is the scan database or one of its sidecars.", err=True)
        raise typer.Exit(2)
    try:
        detector = magic.Magic(mime=True)
    except (magic.MagicException, OSError) as exc:
        typer.echo(f"Cannot initialize libmagic ({type(exc).__name__}).", err=True)
        raise typer.Exit(2) from None

    counts: Counter[Status] = Counter()
    try:
        with closing(open_db(destination)) as connection:
            run_id = start_run(connection, settings.model_dump_json())
            for result in process(
                connection,
                run_id,
                discover(root, excluded),
                settings,
                detector,
                workers,
            ):
                counts[result.status] += 1
            finish_run(connection, run_id)
    except sqlite3.Error as exc:
        typer.echo(f"Cannot write scan database ({type(exc).__name__}).", err=True)
        raise typer.Exit(2) from None

    typer.echo(" ".join(f"{status}={counts[status]}" for status in Status))


class ExportFormat(StrEnum):
    JSON = "json"
    CSV = "csv"


def output_error(exc: Exception) -> None:
    if isinstance(exc, FileExistsError):
        typer.echo("Output already exists. Choose a new path.", err=True)
    else:
        typer.echo(
            f"Cannot read database or write output ({type(exc).__name__}).", err=True
        )


@app.command()
def export(
    format: Annotated[ExportFormat, typer.Option(help="Export format.")],
    out: Annotated[Path, typer.Option(help="New output file.")],
    db: Annotated[Path, typer.Option(help="Source SQLite database.")] = Path(
        "metax.sqlite3"
    ),
    redact: Annotated[
        bool, typer.Option(help="Export a structural summary only.")
    ] = False,
) -> None:
    """Export scan results as JSON or CSV."""
    try:
        with closing(open_existing(db)) as connection, new_output(out) as stream:
            writer = write_json if format == ExportFormat.JSON else write_csv
            writer(connection, stream, redact=redact)
    except (OSError, sqlite3.Error, ValueError) as exc:
        output_error(exc)
        raise typer.Exit(2) from None


@app.command()
def report(
    out: Annotated[Path, typer.Option(help="New HTML report file.")],
    db: Annotated[Path, typer.Option(help="Source SQLite database.")] = Path(
        "metax.sqlite3"
    ),
) -> None:
    """Write an offline HTML review report with problem files first."""
    try:
        with closing(open_existing(db)) as connection, new_output(out) as stream:
            write_report(connection, stream)
    except (OSError, sqlite3.Error, ValueError) as exc:
        output_error(exc)
        raise typer.Exit(2) from None


@app.command()
def correct(
    file_id: Annotated[int, typer.Argument(min=1)],
    field: str,
    value: str,
    db: Annotated[Path, typer.Option(help="Source SQLite database.")] = Path(
        "metax.sqlite3"
    ),
) -> None:
    """Save a manual correction for the current content hash of a file."""
    try:
        with closing(open_existing(db, writable=True)) as connection:
            save_correction(connection, file_id, field, value)
    except CorrectionError as exc:
        typer.echo(f"Cannot save correction: {exc}", err=True)
        raise typer.Exit(2) from None
    except (OSError, sqlite3.Error) as exc:
        typer.echo(
            f"Cannot write correction database ({type(exc).__name__}).", err=True
        )
        raise typer.Exit(2) from None
    typer.echo("Correction saved.")


@app.command()
def retry(
    failed: Annotated[bool, typer.Option(help="Retry failed files.")] = False,
    db: Annotated[Path, typer.Option(help="Source SQLite database.")] = Path(
        "metax.sqlite3"
    ),
    workers: Annotated[int, typer.Option(min=1, max=32)] = 1,
) -> None:
    """Retry failed paths with the last run's configuration."""
    if not failed:
        typer.echo("Specify --failed.", err=True)
        raise typer.Exit(2)
    try:
        with closing(open_existing(db, writable=True)):
            pass
        with closing(open_db(db)) as connection:
            previous = connection.execute(
                "SELECT config_json FROM runs ORDER BY id DESC LIMIT 1"
            ).fetchone()
            settings = Config.model_validate_json(previous[0]) if previous else Config()
            run_id = start_run(connection, settings.model_dump_json())
            detector = magic.Magic(mime=True)
            counts: Counter[Status] = Counter()
            for item in process(
                connection,
                run_id,
                failed_paths(connection),
                settings,
                detector,
                workers,
                retry=True,
            ):
                counts[item.status] += 1
            finish_run(connection, run_id)
    except (sqlite3.Error, OSError, ValueError, magic.MagicException) as exc:
        typer.echo(f"Cannot retry failed files ({type(exc).__name__}).", err=True)
        raise typer.Exit(2) from None
    typer.echo(" ".join(f"{status}={counts[status]}" for status in Status))
