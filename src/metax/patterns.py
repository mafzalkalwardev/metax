"""Conservative content patterns with bounded output and explicit provenance."""

import re
from datetime import date
from urllib.parse import urlsplit

from pydantic import JsonValue

from metax.models import Config, MetadataValue, RawResult

PATTERN = re.compile(
    r"(?P<urls>\bhttps?://[^\s<>\x22\x27]{1,512}(?![^\s<>\x22\x27]))"
    r"|(?P<emails>(?<![\w.+-])[A-Z0-9_%+-]+(?:\.[A-Z0-9_%+-]+)*"
    r"@(?:[A-Z0-9](?:[A-Z0-9-]{0,61}[A-Z0-9])?\.)+[A-Z]{2,63}(?![\w-]))"
    r"|(?P<dates>(?<![\w-])[0-9]{4}-[0-9]{2}-[0-9]{2}(?![\w-]))"
    r"|(?P<amounts>(?<![\w.])(?:[$€£¥]|USD\b|EUR\b|GBP\b|JPY\b|CAD\b|AUD\b)"
    r"[ \t]?[+-]?(?:[0-9]{1,3}(?:,[0-9]{3}){1,5}|[0-9]{1,18})"
    r"(?:\.[0-9]{1,4})?(?![\w]|[.,][0-9]))"
    r"|(?P<phone_numbers>(?<!\w)(?:\+[1-9][0-9]{0,2}[ .-][0-9]"
    r"(?:[ .-]?[0-9]){6,13}|\([2-9][0-9]{2}\)[ \t]?[2-9][0-9]{2}-[0-9]{4}"
    r"|[2-9][0-9]{2}-[2-9][0-9]{2}-[0-9]{4})(?![\w-]))",
    re.IGNORECASE | re.ASCII,
)
AMOUNT = re.compile(r"([$€£¥]|[A-Z]{3})[ \t]?([+-]?[0-9,.]+)", re.IGNORECASE)
DETECTED = frozenset(PATTERN.groupindex)
LIMIT_WARNING = "Rule-based detection reached its match limit"


def normalize_match(field: str, raw: str) -> JsonValue:
    if field == "dates":
        value = date.fromisoformat(raw)
        if not 1900 <= value.year <= 2100:
            raise ValueError("Date outside supported range")
        return value.isoformat()
    if field == "emails":
        local, domain = raw.rsplit("@", 1)
        if len(local) > 64 or len(raw) > 254:
            raise ValueError("Email outside length range")
        return f"{local}@{domain.lower()}"
    if field == "urls":
        parsed = urlsplit(raw)
        if (
            not parsed.hostname
            or parsed.hostname.startswith(".")
            or any(char.isspace() or ord(char) < 32 for char in parsed.hostname)
        ):
            raise ValueError("Missing URL host")
        # Accessing port also validates its syntax and range.
        _ = parsed.port
        return raw
    if field == "phone_numbers":
        digits = re.sub(r"[^0-9]", "", raw)
        if not 7 <= len(digits) <= 15:
            raise ValueError("Invalid phone length")
        return ("+" if raw.startswith("+") else "") + digits

    match = AMOUNT.fullmatch(raw)
    if match is None:
        raise ValueError("Invalid currency amount")
    currency, number = match.groups()
    return {"currency": currency.upper(), "amount": number.replace(",", "")}


def detect(
    text: str,
    source: str,
    result: RawResult,
    config: Config,
    page_number: int | None = None,
) -> None:
    known = {
        (item.field, item.raw, item.source, item.page_number)
        for item in result.fields
        if item.field in DETECTED and isinstance(item.raw, str)
    }
    for match in PATTERN.finditer(text):
        field = match.lastgroup
        assert field is not None
        raw = match.group()
        if field == "urls":
            raw = raw.rstrip(".,;:!?")
            for opener, closer in ("()", "[]", "{}"):
                while raw.endswith(closer) and raw.count(closer) > raw.count(opener):
                    raw = raw[:-1]
        # JSON strings can contain escaped lone surrogates that SQLite cannot store as UTF-8.
        try:
            raw.encode("utf-8")
        except UnicodeEncodeError:
            warning = f"Unencodable {field} from {source}"
            if warning not in result.warnings:
                result.warnings.append(warning)
            continue
        key = (field, raw, source, page_number)
        if key in known:
            continue
        if len(known) >= config.max_detected_fields:
            if LIMIT_WARNING not in result.warnings:
                result.warnings.append(LIMIT_WARNING)
            return
        known.add(key)
        try:
            value = normalize_match(field, raw)
        except ValueError:
            value = None
            warning = f"Invalid {field} from {source}"
            if warning not in result.warnings:
                result.warnings.append(warning)
        result.fields.append(
            MetadataValue(
                field=field,
                raw=raw,
                value=value,
                source=source,
                page_number=page_number,
            )
        )
