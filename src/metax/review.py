"""Review records and version-scoped manual corrections."""

import json
import sqlite3
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, JsonValue

from metax.models import FileResult, MetadataValue
from metax.patterns import DETECTED, PATTERN, normalize_match
from metax.quality import COMMON, COUNTS, normalize

CORRECTIONS_SCHEMA = """
CREATE TABLE IF NOT EXISTS corrections (
    file_id INTEGER NOT NULL REFERENCES files(id),
    sha256 TEXT NOT NULL,
    field TEXT NOT NULL,
    raw TEXT NOT NULL,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (file_id, sha256, field)
);
"""
CORRECTABLE = (
    frozenset(COMMON)
    | COUNTS
    | DETECTED
    | {
        "camera_make",
        "camera_model",
        "captured_at",
        "width",
        "height",
        "orientation",
        "gps",
    }
)


class CorrectionError(ValueError):
    """An error with a message safe to show without exposing input values."""


class Correction(BaseModel):
    field: str
    raw: str
    value: JsonValue
    source: str = "manual"
    sha256: str
    applies: bool
    updated_at: datetime


class ReviewRecord(BaseModel):
    file_id: int
    observation: FileResult
    corrections: list[Correction]


def open_existing(path: Path, *, writable: bool = False) -> sqlite3.Connection:
    mode = "rw" if writable else "ro"
    connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode={mode}", uri=True)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        if writable:
            connection.executescript(CORRECTIONS_SCHEMA)
        else:
            connection.execute("BEGIN")
    except sqlite3.Error:
        connection.close()
        raise
    return connection


def correction_value(field: str, raw: str) -> JsonValue:
    if field not in CORRECTABLE:
        raise CorrectionError("Unknown or non-correctable metadata field")
    if not raw.strip() or len(raw.encode("utf-8")) > 8192:
        raise CorrectionError("Correction must contain between 1 and 8192 UTF-8 bytes")
    if field in DETECTED:
        text = raw.strip()
        match = PATTERN.fullmatch(text)
        if match is None or match.lastgroup != field:
            raise CorrectionError("Invalid value for the requested field")
        return normalize_match(field, text)
    if field == "gps":
        coords = json.loads(raw)
        if not isinstance(coords, dict) or coords.keys() != {"latitude", "longitude"}:
            raise CorrectionError("GPS requires latitude and longitude")
        latitude, longitude = coords["latitude"], coords["longitude"]
        if (
            type(latitude) not in {int, float}
            or type(longitude) not in {int, float}
            or not -90 <= latitude <= 90
            or not -180 <= longitude <= 180
        ):
            raise CorrectionError("Invalid GPS coordinates")
        return {"latitude": latitude, "longitude": longitude}
    value = normalize(MetadataValue(field=field, raw=raw, source="manual"))
    if value is None or value == []:
        raise CorrectionError("Correction is empty")
    return value


def save_correction(
    connection: sqlite3.Connection, file_id: int, field: str, raw: str
) -> None:
    try:
        value = correction_value(field, raw)
    except CorrectionError:
        raise
    except (ValueError, TypeError, OverflowError, RecursionError):
        raise CorrectionError("Invalid value for the requested field") from None
    with connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT sha256 FROM files WHERE id = ?", (file_id,)
        ).fetchone()
        if row is None:
            raise CorrectionError("File ID does not exist")
        if row[0] is None:
            raise CorrectionError("File has no content hash")
        connection.execute(
            """
            INSERT INTO corrections (file_id, sha256, field, raw, value_json)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(file_id, sha256, field) DO UPDATE SET
                raw = excluded.raw, value_json = excluded.value_json,
                updated_at = CURRENT_TIMESTAMP
            """,
            (
                file_id,
                row[0],
                field,
                raw,
                json.dumps(value, ensure_ascii=False, allow_nan=False),
            ),
        )


def records(
    connection: sqlite3.Connection, *, problems_first: bool = False
) -> Iterator[ReviewRecord]:
    has_corrections = (
        connection.execute(
            "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'corrections'"
        ).fetchone()
        is not None
    )
    stale_order = (
        """
        WHEN EXISTS (
            SELECT 1 FROM corrections c WHERE c.file_id = files.id
            AND c.sha256 IS NOT files.sha256
        ) THEN 3
    """
        if has_corrections
        else ""
    )
    ordering = (
        f"""
        CASE status WHEN 'failed' THEN 0 WHEN 'partial' THEN 1 WHEN 'unsupported' THEN 2
        ELSE CASE {stale_order}
            WHEN json_array_length(observation_json, '$.warnings') > 0 THEN 3
            WHEN json_array_length(observation_json, '$.extraction.missing_fields') > 0 THEN 4
            ELSE 5 END
        END, id
    """
        if problems_first
        else "id"
    )
    for file_id, payload in connection.execute(
        f"SELECT id, observation_json FROM files ORDER BY {ordering}"
    ):
        observation = FileResult.model_validate_json(payload)
        corrections = []
        if has_corrections:
            for field, raw, value, digest, timestamp in connection.execute(
                """
                SELECT field, raw, value_json, sha256, updated_at
                FROM corrections WHERE file_id = ? ORDER BY field, updated_at DESC, sha256
                """,
                (file_id,),
            ):
                corrections.append(
                    Correction(
                        field=field,
                        raw=raw,
                        value=json.loads(value),
                        sha256=digest,
                        applies=digest == observation.sha256,
                        updated_at=datetime.fromisoformat(timestamp + "+00:00"),
                    )
                )
        yield ReviewRecord(
            file_id=file_id, observation=observation, corrections=corrections
        )
