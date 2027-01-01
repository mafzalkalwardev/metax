"""Read bounded content for pattern detection inside the extraction worker."""

import json
import re
from collections.abc import Generator, Iterator
from contextlib import closing
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser
from pathlib import Path
from zipfile import ZipFile

from metax.extractors.office import read_xml
from metax.extractors.text import decode, read_text_bytes
from metax.models import Config, RawResult
from metax.patterns import LIMIT_WARNING, detect

WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
SHEET = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
DRAWING = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
OFFICE_PART = re.compile(
    r"word/document\.xml|xl/sharedStrings\.xml|xl/worksheets/sheet[0-9]+\.xml"
    r"|ppt/slides/slide[0-9]+\.xml"
)


class VisibleText(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.suppressed: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.suppressed is None and tag in {"script", "style", "head", "template"}:
            self.suppressed = tag

    def handle_endtag(self, tag: str) -> None:
        if tag == self.suppressed:
            self.suppressed = None

    def handle_data(self, data: str) -> None:
        if self.suppressed is None:
            self.parts.append(data)


def html_text(text: str) -> str:
    parser = VisibleText()
    parser.feed(text)
    parser.close()
    return "\n".join(parser.parts)


def json_strings(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for child in value.values():
            yield from json_strings(child)
    elif isinstance(value, list):
        for child in value:
            yield from json_strings(child)


def chunks(
    path: Path, mime: str, config: Config, result: RawResult
) -> Generator[tuple[str, str, int | None], None, None]:
    if mime == "application/pdf":
        import pypdfium2 as pdfium

        with closing(pdfium.PdfDocument(path)) as document:
            for index in range(min(len(document), config.max_pdf_pages)):
                with (
                    closing(document[index]) as page,
                    closing(page.get_textpage()) as content,
                ):
                    count = min(content.count_chars(), config.max_detection_chars + 1)
                    if count:
                        yield content.get_text_range(0, count), "pdf_text", index + 1
    elif result.extractor_name == "office" and result.mime_type is not None:
        with ZipFile(path) as archive:
            for name in archive.namelist():
                if OFFICE_PART.fullmatch(name):
                    root = read_xml(archive, name, config)
                    if name.startswith("word/"):
                        blocks = (
                            "".join(
                                node.text or "" for node in paragraph.iter(WORD + "t")
                            )
                            for paragraph in root.iter(WORD + "p")
                        )
                        yield "\n".join(blocks), f"office_content:{name}", None
                    else:
                        tag = DRAWING + "t" if name.startswith("ppt/") else SHEET + "t"
                        yield (
                            "\n".join(node.text or "" for node in root.iter(tag)),
                            f"office_content:{name}",
                            None,
                        )
    elif result.extractor_name == "email":
        message = BytesParser(policy=policy.default).parsebytes(
            read_text_bytes(path, config)
        )
        body = message.get_body(preferencelist=("plain", "html"))
        if body is not None and not body.is_attachment():
            text = body.get_content(errors="strict")
            if isinstance(text, str):
                if body.get_content_type() == "text/html":
                    text = html_text(text)
                yield text, "email_body", None
    elif result.extractor_name == "text":
        text = decode(read_text_bytes(path, config))
        if mime == "text/html":
            text = html_text(text)
        if (result.mime_type or mime) == "application/json":
            for item in json_strings(json.loads(text)):
                yield item, "json_string", None
        else:
            yield text, "html_text" if mime == "text/html" else "text_content", None


def detect_content(path: Path, mime: str, config: Config, result: RawResult) -> None:
    remaining = config.max_detection_chars
    with closing(chunks(path, mime, config, result)) as content:
        for text, source, page in content:
            if len(text) > remaining:
                # Drop the trailing token at the budget boundary to avoid partial matches.
                prefix = text[:remaining]
                boundary = max(
                    prefix.rfind(" "), prefix.rfind("\n"), prefix.rfind("\t")
                )
                if boundary >= 0:
                    detect(prefix[:boundary], source, result, config, page)
                result.warnings.append("Rule-based detection reached its text limit")
                return
            detect(text, source, result, config, page)
            remaining -= len(text)
            if LIMIT_WARNING in result.warnings:
                return
