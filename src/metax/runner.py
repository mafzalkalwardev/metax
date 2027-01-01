"""Invoke and supervise the parser subprocess."""

import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Semaphore
from time import monotonic

from pydantic import ValidationError

from metax.models import Config, FileResult, RawResult, Status
from metax.ocr import recognize
from metax.patterns import detect
from metax.quality import validate
from metax.scanner import FORMATS
from metax.worker import (
    MAX_RESULT_BYTES,
    WorkerRequest,
    WorkerResponse,
    select_extractor,
)

COMMAND = (sys.executable, "-I", "-m", "metax.worker")


def extract_file(
    file: FileResult, config: Config, *, ocr_slots: Semaphore | None = None
) -> None:
    if file.sha256 is None or file.mime_type is None or file.status == Status.FAILED:
        return
    path = Path(file.path)
    suffix = path.suffix.lower()
    selected = select_extractor(file.mime_type, suffix)
    if selected is None:
        return
    request = WorkerRequest(
        path=path, sha256=file.sha256, mime_type=file.mime_type, config=config
    )
    started = monotonic()
    error: str | None = None
    try:
        with TemporaryDirectory(prefix="metax-worker-") as temporary:
            process = subprocess.run(
                [*COMMAND, temporary],
                input=request.model_dump_json().encode("utf-8"),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=config.worker_timeout_seconds,
                check=False,
            )
            if process.returncode:
                error = f"Extractor process exited with code {process.returncode}"
            else:
                with (Path(temporary) / "result.json").open("rb") as stream:
                    data = stream.read(MAX_RESULT_BYTES + 1)
                if len(data) > MAX_RESULT_BYTES:
                    error = "Extractor result exceeds size limit"
                else:
                    response = WorkerResponse.model_validate_json(data)
                    file.extraction = response.extraction
                    if response.ocr_pages:
                        with ocr_slots if ocr_slots is not None else nullcontext():
                            recognize(
                                Path(temporary),
                                response.ocr_pages,
                                config,
                                file.extraction,
                            )
    except subprocess.TimeoutExpired:
        # subprocess.run kills and waits for the child before raising.
        error = "Extractor exceeded worker timeout"
    except (OSError, ValidationError) as exc:
        error = f"Cannot run extractor or read its result ({type(exc).__name__})"
    finally:
        file.duration_ms += int((monotonic() - started) * 1000)

    if error:
        file.extraction = RawResult(
            extractor_name=selected.name,
            extractor_version=selected.version,
            errors=[error],
        )
    result = file.extraction
    if result is None:
        return
    if not result.errors and (
        selected.name != "office" or result.mime_type is not None
    ):
        for item in list(result.fields):
            if item.field == "ocr_text" and isinstance(item.raw, str):
                detect(item.raw, item.source, result, config, item.page_number)
        validate(result)
    file.errors.extend(result.errors)
    file.warnings.extend(result.warnings)
    if result.errors:
        file.status = Status.FAILED
        return

    if selected.name == "office" and result.mime_type is None:
        file.status = Status.UNSUPPORTED
        if not file.warnings:
            file.warnings.append(
                "Archive does not identify a supported Office document"
            )
        return

    if result.mime_type is not None:
        file.mime_type = result.mime_type
        file.extension_mismatch = FORMATS.get(suffix) != result.mime_type
        file.warnings = [
            warning
            for warning in file.warnings
            if warning
            not in {
                "Content type is unsupported or could not be identified",
                "Content signature identifies generic text",
                "Extension does not match detected content type",
            }
        ]
        if file.extension_mismatch:
            file.warnings.append("Extension does not match detected content type")
    file.status = Status.PARTIAL if result.warnings else Status.OK
