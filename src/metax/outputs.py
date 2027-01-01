"""Write local review outputs from a consistent database snapshot."""

import csv
import json
import os
import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TextIO, cast

from jinja2 import Environment, PackageLoader, select_autoescape
from pydantic import JsonValue

from metax.review import ReviewRecord, records

FORMULA = re.compile(r"^[\s\x00-\x1f\ufeff]*[=+\-@＝＋－＠]")
SAFE_NUMBERS = {
    "page_count",
    "word_count",
    "row_count",
    "slide_count",
    "width",
    "height",
    "orientation",
}


@contextmanager
def new_output(path: Path) -> Iterator[TextIO]:
    """Publish a complete output without replacing any existing file."""
    temporary: Path | None = None
    try:
        with NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="",
            prefix=".metax-",
            suffix=".tmp",
            dir=path.parent,
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
            yield cast(TextIO, stream)
        if os.name == "nt":
            # On Windows rename fails if the destination already exists.
            temporary.rename(path)
        else:
            os.link(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def safe_counts(record: ReviewRecord) -> dict[str, list[int]]:
    counts: dict[str, list[int]] = {}
    extraction = record.observation.extraction
    active = {item.field for item in record.corrections if item.applies}
    if extraction is not None:
        for item in extraction.fields:
            if (
                item.field in SAFE_NUMBERS - active
                and type(item.value) is int
                and item.value >= 0
            ):
                counts.setdefault(item.field, []).append(item.value)
    for correction in record.corrections:
        if (
            correction.applies
            and correction.field in SAFE_NUMBERS
            and type(correction.value) is int
        ):
            counts[correction.field] = [correction.value]
    return counts


def redacted_record(record: ReviewRecord) -> dict[str, JsonValue]:
    observation = record.observation
    return {
        "file_id": record.file_id,
        "status": observation.status.value,
        "size_bytes": observation.size_bytes,
        "extension_mismatch": observation.extension_mismatch,
        "warning_count": len(observation.warnings),
        "error_count": len(observation.errors),
        "active_correction_count": sum(item.applies for item in record.corrections),
        "stale_correction_count": sum(not item.applies for item in record.corrections),
        "numeric_metadata": {
            key: list(values) for key, values in safe_counts(record).items()
        },
    }


def write_json(connection: sqlite3.Connection, stream: TextIO, *, redact: bool) -> None:
    stream.write("[")
    separator = "\n"
    for record in records(connection):
        stream.write(separator)
        if redact:
            json.dump(
                redacted_record(record), stream, ensure_ascii=False, allow_nan=False
            )
        else:
            stream.write(record.model_dump_json())
        separator = ",\n"
    stream.write("\n]\n")


def csv_cell(value: object) -> object:
    if not isinstance(value, str):
        return value
    if value.startswith(("\t", "\r", "\n")) or FORMULA.match(value):
        return "'" + value
    return value


def csv_value(value: object) -> object:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, allow_nan=False)
    return value


def csv_rows(record: ReviewRecord) -> Iterator[list[object]]:
    observation = record.observation
    extraction = observation.extraction
    prefix: list[object] = [
        record.file_id,
        observation.status.value,
        observation.path,
        observation.filename,
        observation.mime_type,
        observation.size_bytes,
        observation.sha256,
        observation.extension_mismatch,
        observation.fs_modified_at,
        observation.pipeline_version,
        observation.extracted_at,
        observation.duration_ms,
        extraction.extractor_name if extraction else None,
        extraction.extractor_version if extraction else None,
        extraction.ocr_version if extraction else None,
        extraction.quality_version if extraction else None,
        csv_value(observation.warnings),
        csv_value(observation.errors),
        csv_value(extraction.missing_fields) if extraction else None,
    ]
    active = {item.field for item in record.corrections if item.applies}
    yield [*prefix, "inventory", *([None] * 9)]
    if extraction:
        for item in extraction.fields:
            yield [
                *prefix,
                "extracted",
                item.field,
                csv_value(item.raw),
                csv_value(item.value),
                item.source,
                item.page_number,
                item.confidence,
                item.field not in active,
                None,
                None,
            ]
    for correction in record.corrections:
        yield [
            *prefix,
            "correction",
            correction.field,
            correction.raw,
            csv_value(correction.value),
            correction.source,
            None,
            None,
            correction.applies,
            correction.sha256,
            correction.updated_at,
        ]


def write_csv(connection: sqlite3.Connection, stream: TextIO, *, redact: bool) -> None:
    writer = csv.writer(stream, quoting=csv.QUOTE_ALL)
    if redact:
        writer.writerow(
            [
                "file_id",
                "status",
                "size_bytes",
                "extension_mismatch",
                "warning_count",
                "error_count",
                "active_correction_count",
                "stale_correction_count",
                "numeric_metadata",
            ]
        )
        for record in records(connection):
            redacted_cells = (
                csv_value(value) for value in redacted_record(record).values()
            )
            writer.writerow([csv_cell(value) for value in redacted_cells])
    else:
        writer.writerow(
            [
                "file_id",
                "status",
                "path",
                "filename",
                "mime_type",
                "size_bytes",
                "sha256",
                "extension_mismatch",
                "fs_modified_at",
                "pipeline_version",
                "extracted_at",
                "duration_ms",
                "extractor_name",
                "extractor_version",
                "ocr_version",
                "quality_version",
                "warnings",
                "errors",
                "missing_fields",
                "row_kind",
                "field",
                "raw",
                "value",
                "source",
                "page_number",
                "confidence",
                "effective",
                "correction_sha256",
                "corrected_at",
            ]
        )
        for record in records(connection):
            for row in csv_rows(record):
                writer.writerow([csv_cell(value) for value in row])


def write_report(connection: sqlite3.Connection, stream: TextIO) -> None:
    environment = Environment(
        loader=PackageLoader("metax"), autoescape=select_autoescape(("html",))
    )
    template = environment.get_template("report.html")
    stream.writelines(
        template.generate(records=records(connection, problems_first=True))
    )
