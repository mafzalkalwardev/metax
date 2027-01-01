"""Prepare bounded OCR inputs inside the parser worker."""

from contextlib import closing
from math import ceil
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image

from metax.models import Config, RawResult


def prepare_ocr(
    source: Path, directory: Path, mime: str, config: Config, result: RawResult
) -> list[int]:
    if config.ocr == "off":
        return []
    if mime.startswith("image/"):
        with Image.open(source, formats=["JPEG", "PNG", "TIFF", "WEBP"]) as image:
            if image.width * image.height > config.max_image_pixels:
                result.warnings.append("OCR image exceeds pixel limit")
                return []
            image.convert("RGB").save(directory / "ocr-1.png")
        return [1]
    if mime != "application/pdf":
        return []

    prepared: list[int] = []
    with closing(pdfium.PdfDocument(source)) as document:
        if len(document) > config.max_pdf_pages:
            result.warnings.append("OCR PDF exceeds page limit")
            return []
        for index in range(len(document)):
            with closing(document[index]) as page:
                if config.ocr == "auto":
                    with closing(page.get_textpage()) as text_page:
                        count = min(text_page.count_chars(), 4096)
                        text = text_page.get_text_range(0, count) if count else ""
                    if (
                        sum(not char.isspace() for char in text)
                        >= config.ocr_min_text_chars
                    ):
                        continue
                if len(prepared) >= config.max_ocr_pages:
                    result.warnings.append("OCR page limit reached")
                    break
                width, height = page.get_size()
                scale = config.ocr_dpi / 72
                if (
                    width <= 0
                    or height <= 0
                    or (
                        ceil(width * scale) * ceil(height * scale)
                        > config.max_image_pixels
                    )
                ):
                    result.warnings.append(f"OCR page {index + 1} exceeds pixel limit")
                    continue
                with closing(page.render(scale=scale, draw_annots=False)) as bitmap:
                    bitmap.to_pil().save(directory / f"ocr-{index + 1}.png")
                prepared.append(index + 1)
    return prepared
