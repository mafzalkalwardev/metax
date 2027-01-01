"""Bounded extraction scheduling and persistent reuse of completed results."""

import json
import shutil
import sqlite3
from collections.abc import Iterable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from itertools import islice
from pathlib import Path
from threading import Semaphore

import magic

from metax.models import Config, FileResult, Status
from metax.runner import extract_file
from metax.scanner import inspect_file
from metax.storage import store


def engine_identity(config: Config) -> str:
    executable = shutil.which("tesseract") if config.ocr != "off" else None
    if executable:
        try:
            info = Path(executable).stat()
            return f"{executable}:{info.st_size}:{info.st_mtime_ns}"
        except OSError:
            pass
    return ""


def cache_key(file: FileResult, config_key: str) -> str | None:
    if file.sha256 is None or file.status == Status.FAILED:
        return None
    return json.dumps(
        [
            file.sha256,
            file.pipeline_version,
            file.mime_type,
            Path(file.path).suffix.lower(),
            config_key,
        ]
    )


def reuse(file: FileResult, cached: FileResult) -> None:
    file.mime_type = cached.mime_type
    file.extension_mismatch = cached.extension_mismatch
    file.status = cached.status
    file.warnings = cached.warnings
    file.errors = cached.errors
    file.extraction = cached.extraction
    file.reused = True


def extract(file: FileResult, config: Config, ocr_slots: Semaphore) -> FileResult:
    try:
        extract_file(file, config, ocr_slots=ocr_slots)
    except Exception as exc:  # noqa: BLE001 - contain unexpected per-file failures
        file.status = Status.FAILED
        file.errors.append(f"Extraction failed ({type(exc).__name__})")
    return file


def process(
    connection: sqlite3.Connection,
    run_id: int,
    inputs: Iterable[Path | FileResult],
    config: Config,
    detector: magic.Magic,
    workers: int,
    *,
    retry: bool = False,
) -> Iterator[FileResult]:
    config_key = json.dumps([config.model_dump_json(), engine_identity(config)])
    ocr_slots = Semaphore(config.ocr_workers)
    source = iter(inputs)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        while batch := list(islice(source, workers)):
            pending: dict[str, Future[FileResult]] = {}
            work: list[
                tuple[FileResult, str | None, Future[FileResult] | None, bool]
            ] = []
            for item in batch:
                file = (
                    item
                    if isinstance(item, FileResult)
                    else inspect_file(item, config, detector)
                )
                key = cache_key(file, config_key)
                if key is not None and not retry:
                    row = connection.execute(
                        "SELECT observation_json FROM results WHERE cache_key = ?",
                        (key,),
                    ).fetchone()
                    if row is not None:
                        reuse(file, FileResult.model_validate_json(row[0]))
                        work.append((file, key, None, False))
                        continue
                    if key in pending:
                        work.append((file, key, pending[key], True))
                        continue
                submitted = pool.submit(extract, file, config, ocr_slots)
                if key is not None:
                    pending[key] = submitted
                work.append((file, key, submitted, False))

            for file, key, future, duplicate in work:
                if future is not None:
                    completed = future.result()
                    if duplicate and completed.status == Status.OK:
                        reuse(file, completed)
                    elif duplicate:
                        file = extract(file, config, ocr_slots)
                    else:
                        file = completed
                store(connection, run_id, file, cache_key=key)
                yield file


def failed_paths(connection: sqlite3.Connection) -> Iterator[Path]:
    last_id = 0
    while row := connection.execute(
        "SELECT id, path FROM files WHERE status = 'failed' AND id > ? ORDER BY id LIMIT 1",
        (last_id,),
    ).fetchone():
        last_id, path = row
        yield Path(path)
