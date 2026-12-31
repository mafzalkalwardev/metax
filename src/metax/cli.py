import os
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path
from typing import Annotated

import magic
import typer
from pydantic import ValidationError

from metax.models import Config, FileResult, Status
from metax.runner import extract_file
from metax.scanner import discover, inspect_file
from metax.storage import finish_run, open_db, start_run, store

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
            for item in discover(root, excluded):
                result = (
                    item
                    if isinstance(item, FileResult)
                    else inspect_file(item, settings, detector)
                )
                extract_file(result, settings)
                store(connection, run_id, result)
                counts[result.status] += 1
            finish_run(connection, run_id)
    except sqlite3.Error as exc:
        typer.echo(f"Cannot write scan database ({type(exc).__name__}).", err=True)
        raise typer.Exit(2) from None

    typer.echo(" ".join(f"{status}={counts[status]}" for status in Status))
