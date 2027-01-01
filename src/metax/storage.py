import sqlite3
from pathlib import Path

from metax.models import FileResult
from metax.review import CORRECTIONS_SCHEMA

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at TEXT,
    config_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS results (
    cache_key TEXT PRIMARY KEY,
    observation_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY,
    path TEXT NOT NULL UNIQUE,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    status TEXT NOT NULL,
    sha256 TEXT,
    mime_type TEXT,
    observation_json TEXT NOT NULL
);
"""


def open_db(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(SCHEMA + CORRECTIONS_SCHEMA)
    except Exception:
        connection.close()
        raise
    return connection


def start_run(connection: sqlite3.Connection, config_json: str) -> int:
    with connection:
        row = connection.execute(
            "INSERT INTO runs (config_json) VALUES (?) RETURNING id", (config_json,)
        ).fetchone()
        assert row is not None
        return int(row[0])


def store(
    connection: sqlite3.Connection,
    run_id: int,
    result: FileResult,
    *,
    cache_key: str | None = None,
) -> None:
    with connection:
        if cache_key is not None and result.status == "ok" and not result.reused:
            connection.execute(
                "INSERT OR REPLACE INTO results VALUES (?, ?)",
                (cache_key, result.model_dump_json()),
            )
        connection.execute(
            """
            INSERT INTO files (path, run_id, status, sha256, mime_type, observation_json)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(path) DO UPDATE SET
                run_id = excluded.run_id,
                status = excluded.status,
                sha256 = excluded.sha256,
                mime_type = excluded.mime_type,
                observation_json = excluded.observation_json
            """,
            (
                result.path,
                run_id,
                result.status,
                result.sha256,
                result.mime_type,
                result.model_dump_json(),
            ),
        )


def finish_run(connection: sqlite3.Connection, run_id: int) -> None:
    with connection:
        connection.execute(
            "UPDATE runs SET finished_at = CURRENT_TIMESTAMP WHERE id = ?", (run_id,)
        )
