"""Run the local Tesseract engine against worker-generated images."""

import shutil
from pathlib import Path
from time import monotonic

import pytesseract

from metax.models import Config, MetadataValue, RawResult


def recognize(
    directory: Path, pages: list[int], config: Config, result: RawResult
) -> None:
    if not pages:
        return
    executable = shutil.which("tesseract")
    if executable is None:
        result.warnings.append("Local Tesseract executable is unavailable")
        return

    pytesseract.pytesseract.tesseract_cmd = executable
    result.ocr_version = "1"
    deadline = monotonic() + config.ocr_timeout_seconds
    remaining_bytes = config.max_ocr_text_bytes
    for page in pages:
        seconds = deadline - monotonic()
        if seconds <= 0:
            result.warnings.append("OCR exceeded its time budget")
            break
        try:
            text: str = pytesseract.image_to_string(
                str(directory / f"ocr-{page}.png"),
                lang="eng",
                timeout=seconds,
            )
        except pytesseract.TesseractError:
            result.warnings.append(f"Tesseract failed on OCR page {page}")
            continue
        except RuntimeError:
            result.warnings.append("OCR exceeded its time budget")
            break
        except (OSError, UnicodeError) as exc:
            result.warnings.append(f"OCR page {page} failed ({type(exc).__name__})")
            continue
        encoded = text.encode("utf-8")
        if len(encoded) > remaining_bytes:
            result.warnings.append("OCR output exceeds text byte limit")
            break
        remaining_bytes -= len(encoded)
        if text.strip():
            result.fields.append(
                MetadataValue(
                    field="ocr_text", raw=text, source="tesseract", page_number=page
                )
            )
