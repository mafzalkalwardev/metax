"""Subprocess entry point for parsing one bounded input snapshot."""

import hashlib
import os
import stat
import sys
from pathlib import Path

from pydantic import BaseModel

from metax.extractor import Extractor
from metax.extractors import RejectedInput
from metax.extractors.image import ImageExtractor
from metax.extractors.office import OfficeExtractor
from metax.extractors.pdf import PdfExtractor
from metax.extractors.text import EmailExtractor, TextExtractor
from metax.models import Config, RawResult

MAX_RESULT_BYTES = 1024 * 1024
ZIP_TYPES = frozenset({"application/zip", "application/x-zip-compressed"})


class WorkerRequest(BaseModel):
    path: Path
    sha256: str
    mime_type: str
    config: Config


def select_extractor(mime_type: str, suffix: str) -> Extractor | None:
    for extractor in (
        PdfExtractor(),
        ImageExtractor(),
        OfficeExtractor(),
        EmailExtractor(),
    ):
        if mime_type in extractor.mime_types:
            return extractor
    if mime_type in ZIP_TYPES:
        return OfficeExtractor()
    if mime_type == "text/plain" and suffix == ".eml":
        return EmailExtractor()
    if mime_type == "text/plain" and suffix in {".json", ".csv"}:
        return TextExtractor({".json": "application/json", ".csv": "text/csv"}[suffix])
    if mime_type in TextExtractor.mime_types:
        return TextExtractor(mime_type)
    return None


def snapshot(request: WorkerRequest, destination: Path) -> None:
    limit = min(request.config.max_file_bytes, request.config.max_parser_bytes)
    digest = hashlib.sha256()
    total = 0
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(request.path, flags), "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise RejectedInput("Input is no longer a regular file")
        if info.st_size > limit:
            raise RejectedInput("File exceeds parser byte limit")
        with destination.open("xb") as target:
            while chunk := source.read(min(1024 * 1024, limit - total + 1)):
                total += len(chunk)
                if total > limit:
                    raise RejectedInput("File exceeds parser byte limit")
                digest.update(chunk)
                target.write(chunk)
    if digest.hexdigest() != request.sha256:
        raise RejectedInput("Input changed between inventory and extraction")


def run(request: WorkerRequest, directory: Path) -> RawResult:
    extractor = select_extractor(request.mime_type, request.path.suffix.lower())
    if extractor is None:
        raise ValueError("No extractor selected")
    result = RawResult(
        extractor_name=extractor.name, extractor_version=extractor.version
    )
    try:
        copy = directory / "input"
        snapshot(request, copy)
        result = extractor.extract(copy, request.config)
        if len(result.model_dump_json().encode("utf-8")) > MAX_RESULT_BYTES:
            raise RejectedInput("Extracted metadata exceeds result size limit")
    except RejectedInput as exc:
        result = RawResult(
            extractor_name=extractor.name,
            extractor_version=extractor.version,
            errors=[str(exc)],
        )
    except OSError as exc:
        result = RawResult(
            extractor_name=extractor.name,
            extractor_version=extractor.version,
            errors=[f"Input could not be read or parsed ({type(exc).__name__})"],
        )
    except Exception as exc:  # noqa: BLE001 - isolate parser failures
        result = RawResult(
            extractor_name=extractor.name,
            extractor_version=extractor.version,
            errors=[f"Input could not be parsed ({type(exc).__name__})"],
        )
    return result


def main() -> None:
    directory = Path(sys.argv[1])
    request = WorkerRequest.model_validate_json(sys.stdin.buffer.read())
    (directory / "result.json").write_text(
        run(request, directory).model_dump_json(), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
