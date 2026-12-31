import codecs
import csv
import io
import json
import re
from email import policy
from email.parser import BytesHeaderParser
from html.parser import HTMLParser
from pathlib import Path

from metax.extractors import RejectedInput
from metax.models import Config, MetadataValue, RawResult

WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)*", re.UNICODE)


def read_text_bytes(path: Path, config: Config) -> bytes:
    with path.open("rb") as stream:
        content = stream.read(config.max_text_bytes + 1)
    if len(content) > config.max_text_bytes:
        raise RejectedInput("Text exceeds parser byte limit")
    return content


def decode(content: bytes) -> str:
    if content.startswith((codecs.BOM_UTF32_BE, codecs.BOM_UTF32_LE)):
        return content.decode("utf-32")
    if content.startswith((codecs.BOM_UTF16_BE, codecs.BOM_UTF16_LE)):
        return content.decode("utf-16")
    return content.decode("utf-8-sig")


class HtmlMetadata(HTMLParser):
    def __init__(self, result: RawResult):
        super().__init__(convert_charrefs=True)
        self.result = result
        self.title: list[str] | None = None

    def add(self, field: str, raw: str) -> None:
        if raw.strip():
            self.result.fields.append(
                MetadataValue(field=field, raw=raw, source="html_metadata")
            )

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "title":
            self.title = []
        if tag == "html":
            self.add("language", values.get("lang") or "")
        if tag == "meta":
            fields = {
                "author": "authors",
                "keywords": "keywords",
                "description": "subject",
            }
            field = fields.get((values.get("name") or "").lower())
            if field:
                self.add(field, values.get("content") or "")

    def handle_data(self, data: str) -> None:
        if self.title is not None:
            self.title.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "title" and self.title is not None:
            self.add("title", "".join(self.title))
            self.title = None


class TextExtractor:
    name = "text"
    version = "1"
    mime_types = frozenset(
        {"text/plain", "text/markdown", "text/csv", "application/json", "text/html"}
    )

    def __init__(self, mime_type: str):
        self.mime_type = mime_type

    def extract(self, path: Path, config: Config) -> RawResult:
        result = RawResult(extractor_name=self.name, extractor_version=self.version)
        text = decode(read_text_bytes(path, config))
        if self.mime_type == "text/html":
            parser = HtmlMetadata(result)
            parser.feed(text)
            parser.close()
        elif self.mime_type == "application/json":
            try:
                json.loads(text, parse_constant=reject_json_constant)
            except (ValueError, RecursionError):
                raise RejectedInput("Invalid or excessively nested JSON") from None
            result.mime_type = self.mime_type
        elif self.mime_type == "text/csv":
            try:
                count = sum(
                    1
                    for row in csv.reader(io.StringIO(text, newline=""), strict=True)
                    if row
                )
            except csv.Error:
                raise RejectedInput(
                    "Invalid CSV or field exceeds parser limit"
                ) from None
            result.fields.append(
                MetadataValue(
                    field="row_count", value=count, raw=count, source="csv_records"
                )
            )
        elif self.mime_type in {"text/plain", "text/markdown"}:
            count = sum(1 for _ in WORD.finditer(text))
            result.fields.append(
                MetadataValue(
                    field="word_count", value=count, raw=count, source="text_word_count"
                )
            )
        return result


def reject_json_constant(_value: str) -> None:
    raise ValueError("Nonstandard JSON constant")


class EmailExtractor:
    name = "email"
    version = "1"
    mime_types = frozenset({"message/rfc822"})

    def extract(self, path: Path, config: Config) -> RawResult:
        result = RawResult(extractor_name=self.name, extractor_version=self.version)
        # Feed only the bounded header block to the email parser.
        headers = bytearray()
        with path.open("rb") as stream:
            while len(headers) <= config.max_text_bytes:
                line = stream.readline(config.max_text_bytes + 1 - len(headers))
                if not line or line in (b"\n", b"\r\n"):
                    break
                headers.extend(line)
        if len(headers) > config.max_text_bytes:
            raise RejectedInput("Email headers exceed parser byte limit")
        message = BytesHeaderParser(policy=policy.default).parse(io.BytesIO(headers))
        pairs = list(message.raw_items())
        if not any(
            name.lower() in {"from", "date", "subject", "message-id", "mime-version"}
            for name, _ in pairs
        ):
            raise RejectedInput("No recognized email headers")
        result.mime_type = "message/rfc822"
        fields = {"subject": "subject", "from": "authors", "date": "created_at"}
        for name, raw in pairs:
            field = fields.get(name.lower())
            if field and raw:
                # Surrogate escapes from malformed byte sequences cannot be serialized as UTF-8.
                safe_raw = raw.encode("utf-8", errors="backslashreplace").decode(
                    "utf-8"
                )
                if safe_raw != raw:
                    result.warnings.append(
                        "Email header contains escaped undecodable bytes"
                    )
                result.fields.append(
                    MetadataValue(field=field, raw=safe_raw, source="email_header")
                )
        if message.defects:
            result.warnings.append("Email header parser reported structural defects")
        return result
