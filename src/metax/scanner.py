import hashlib
import os
import stat
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic

import magic

from metax.models import Config, FileResult, Status

SAMPLE_BYTES = 64 * 1024
CHUNK_BYTES = 1024 * 1024
FORMATS = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".tiff": "image/tiff",
    ".tif": "image/tiff",
    ".webp": "image/webp",
    ".txt": "text/plain",
    ".md": "text/plain",
    ".csv": "text/csv",
    ".json": "application/json",
    ".html": "text/html",
    ".htm": "text/html",
    ".eml": "message/rfc822",
}
SUPPORTED = frozenset(FORMATS.values())
AMBIGUOUS_TEXT = {".txt", ".md", ".csv", ".json", ".html", ".htm", ".eml"}


def failure(path: Path, reason: str) -> FileResult:
    return FileResult(
        path=str(path),
        filename=path.name,
        extracted_at=datetime.now(UTC),
        errors=[reason],
    )


def readable_error(action: str, exc: OSError) -> str:
    code = getattr(exc, "winerror", None) or exc.errno
    return f"{action} ({type(exc).__name__}, code {code})"


def skipped(info: os.stat_result) -> bool:
    attributes = getattr(info, "st_file_attributes", 0)
    flags = stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_REPARSE_POINT
    return stat.S_ISLNK(info.st_mode) or bool(attributes & flags)


def discover(root: Path, excluded: set[Path]) -> Iterator[Path | FileResult]:
    def walk(path: Path, explicit: bool = False) -> Iterator[Path | FileResult]:
        if path in excluded or (
            not explicit
            and (
                path.name.startswith((".", "~"))
                or path.suffix.lower() in {".tmp", ".swp"}
            )
        ):
            return
        try:
            info = path.lstat()
        except OSError as exc:
            yield failure(path, readable_error("Cannot inspect path", exc))
            return
        if skipped(info):
            return
        if stat.S_ISREG(info.st_mode):
            yield path
        elif stat.S_ISDIR(info.st_mode):
            try:
                with os.scandir(path) as entries:
                    for entry in entries:
                        yield from walk(Path(entry.path))
            except OSError as exc:
                yield failure(path, readable_error("Cannot list directory", exc))
        else:
            yield failure(path, "Input is not a regular file")

    yield from walk(root, explicit=True)


def inspect_file(path: Path, config: Config, detector: magic.Magic) -> FileResult:
    started = monotonic()
    result = failure(path, "Inspection did not complete")
    try:
        before = path.lstat()
        if skipped(before) or not stat.S_ISREG(before.st_mode):
            result.errors = ["Input is no longer a regular file"]
            return result
        result.size_bytes = before.st_size
        result.fs_modified_at = datetime.fromtimestamp(before.st_mtime, UTC)
        if before.st_size > config.max_file_bytes:
            result.errors = ["File exceeds configured size limit"]
            return result

        digest = hashlib.sha256()
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
        flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not os.path.samestat(before, opened) or not stat.S_ISREG(opened.st_mode):
                result.errors = ["Input changed before reading"]
                return result
            sample = stream.read(min(SAMPLE_BYTES, config.max_file_bytes + 1))
            total = len(sample)
            digest.update(sample)
            while total <= config.max_file_bytes:
                chunk = stream.read(min(CHUNK_BYTES, config.max_file_bytes - total + 1))
                if not chunk:
                    break
                total += len(chunk)
                digest.update(chunk)
            after = os.fstat(stream.fileno())

        if total > config.max_file_bytes:
            result.errors = ["File exceeds configured size limit"]
            return result
        if total != before.st_size or before.st_mtime_ns != after.st_mtime_ns:
            result.errors = ["Input changed while reading"]
            return result

        result.sha256 = digest.hexdigest()
        detected: str = detector.from_buffer(sample)
        if detected == "application/octet-stream" and sample.startswith(
            (b"PK\x03\x04", b"PK\x05\x06")
        ):
            detected = "application/zip"
        result.mime_type = detected
        suffix = path.suffix.lower()
        expected = FORMATS.get(suffix)
        if (
            detected == "text/plain"
            and suffix in AMBIGUOUS_TEXT
            and expected != detected
        ):
            result.warnings.append("Content signature identifies generic text")
        elif detected in SUPPORTED:
            result.extension_mismatch = expected != detected
        if result.extension_mismatch:
            result.warnings.append("Extension does not match detected content type")
        result.status = Status.OK if detected in SUPPORTED else Status.UNSUPPORTED
        if result.status == Status.UNSUPPORTED:
            result.warnings.append(
                "Content type is unsupported or could not be identified"
            )
        result.errors = []
    except OSError as exc:
        result.errors = [readable_error("Cannot read input", exc)]
    except Exception as exc:  # noqa: BLE001 - isolate file failures
        result.errors = [f"File inspection failed ({type(exc).__name__})"]
    finally:
        result.duration_ms = int((monotonic() - started) * 1000)
    return result
