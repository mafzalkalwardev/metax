"""Normalize explicit native metadata without discarding source values."""

import re
import unicodedata
from datetime import date, datetime
from email.header import decode_header, make_header
from email.utils import parsedate_to_datetime
from fractions import Fraction

from pydantic import JsonValue

from metax.models import MetadataValue, RawResult

DATE_FIELDS = frozenset({"created_at", "modified_at", "captured_at"})
TEXT_FIELDS = frozenset({"title", "subject", "camera_make", "camera_model"})
COUNTS = frozenset({"page_count", "word_count", "row_count", "slide_count"})
COMMON = (
    "title",
    "authors",
    "subject",
    "keywords",
    "created_at",
    "modified_at",
    "language",
    "page_count",
    "word_count",
)
PDF_DATE = re.compile(
    r"(?:D:)?([0-9]{4}(?:[0-9]{2}){0,5})(Z|[+-][0-9]{2}(?:'?[0-9]{2}'?)?)?"
)
ISO_DATE = re.compile(
    r"[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2}(?:[Tt ][0-9]{2}"
    r"(?::[0-9]{2}(?::[0-9]{2}(?:\.[0-9]{1,6})?)?)?(?:[Zz]|[+-][0-9]{2}:?[0-9]{2})?)?)?)?"
)


def clean_text(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value).split())


def normalize_date(raw: str, source: str) -> str:
    raw = raw.strip()
    if source == "email_header":
        value = parsedate_to_datetime(raw)
        if not 1900 <= value.year <= 2100:
            raise ValueError("Date outside supported range")
        return value.isoformat()
    if source == "pdf_info":
        match = PDF_DATE.fullmatch(raw)
        if match is None:
            raise ValueError("Invalid PDF date")
        digits, zone = match.groups()
        raw = digits[:4]
        for start, separator in ((4, "-"), (6, "-"), (8, "T"), (10, ":"), (12, ":")):
            if len(digits) > start:
                raw += separator + digits[start : start + 2]
        if zone:
            if len(digits) < 10:
                raise ValueError("Offset without a time")
            offset = zone.replace("'", "")
            raw += (
                "+00:00" if offset == "Z" else offset[:3] + ":" + (offset[3:] or "00")
            )
    elif source == "exif_datetime_original":
        if not re.fullmatch(
            r"[0-9]{4}:[0-9]{2}:[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}", raw
        ):
            raise ValueError("Invalid EXIF date")
        raw = raw.replace(":", "-", 2)

    if not ISO_DATE.fullmatch(raw) or not 1900 <= int(raw[:4]) <= 2100:
        raise ValueError("Invalid or out-of-range date")
    if len(raw) == 4:
        return raw
    if len(raw) == 7:
        date.fromisoformat(raw + "-01")
        return raw
    if len(raw) == 10:
        return date.fromisoformat(raw).isoformat()

    offset_match = re.search(r"[+-]([0-9]{2}):?([0-9]{2})$", raw[11:])
    if offset_match and (int(offset_match[1]) > 23 or int(offset_match[2]) > 59):
        raise ValueError("Invalid date offset")
    stamp = datetime.fromisoformat(raw.replace("z", "Z"))
    clock = re.split(r"[Zz+-]", raw[11:], maxsplit=1)[0]
    precision = {0: "hours", 1: "minutes", 2: "seconds"}[clock.count(":")]
    if "." in clock:
        precision = "microseconds"
    return stamp.isoformat(timespec=precision)


def normalize_gps(raw: JsonValue) -> JsonValue:
    if not isinstance(raw, dict) or len(raw) != 1:
        raise ValueError("Invalid GPS component")
    name, component = next(iter(raw.items()))
    if name in {"latitude_ref", "longitude_ref"}:
        allowed = {"N", "S"} if name == "latitude_ref" else {"E", "W"}
        if not isinstance(component, str) or component not in allowed:
            raise ValueError("Invalid GPS reference")
        return {name: component}
    if name not in {"latitude", "longitude"} or not isinstance(component, list):
        raise ValueError("Invalid GPS coordinates")
    if len(component) != 3 or not all(
        isinstance(item, str) and re.fullmatch(r"[0-9]{1,12}(?:[./][0-9]{1,12})?", item)
        for item in component
    ):
        raise ValueError("Invalid GPS degree components")
    degrees, minutes, seconds = (Fraction(str(item)) for item in component)
    decimal = degrees + minutes / 60 + seconds / 3600
    if minutes >= 60 or seconds >= 60 or decimal > (90 if name == "latitude" else 180):
        raise ValueError("GPS coordinate outside valid range")
    return {name: float(decimal)}


def normalize(field: MetadataValue) -> JsonValue:
    name, raw = field.field, field.raw
    if name in COUNTS or name in {"width", "height", "orientation"}:
        if type(raw) is int:
            number = raw
        elif isinstance(raw, str) and re.fullmatch(r"[0-9]{1,18}", raw.strip()):
            number = int(raw.strip())
        else:
            raise ValueError("Expected integer")
        if number < (0 if name in COUNTS else 1) or (
            name == "orientation" and number > 8
        ):
            raise ValueError("Integer outside field range")
        return number
    if name == "gps":
        return normalize_gps(raw)
    if name not in DATE_FIELDS | TEXT_FIELDS | {"authors", "keywords", "language"}:
        return field.value
    if not isinstance(raw, str):
        raise TypeError("Expected text")
    if name in DATE_FIELDS:
        return normalize_date(raw, field.source)
    if field.source == "email_header":
        raw = str(make_header(decode_header(raw)))
    text = clean_text(raw)
    if not text:
        return None
    if name == "authors":
        # Preserve the supplied string as one item when author boundaries are ambiguous.
        return [text]
    if name == "keywords":
        return list(
            dict.fromkeys(
                clean_text(item) for item in re.split(r"[,;]", text) if item.strip()
            )
        )
    if name == "language":
        if not re.fullmatch(r"(?:[A-Za-z]{2,8}|[xXiI])(?:-[A-Za-z0-9]{1,8})*", text):
            raise ValueError("Invalid language tag")
        return text.lower()
    return text


def validate(result: RawResult) -> None:
    values: dict[str, list[JsonValue]] = {}
    for item in result.fields:
        try:
            item.value = normalize(item)
        except (ValueError, TypeError, OverflowError, ZeroDivisionError, LookupError):
            item.value = None
            warning = f"Invalid {item.field} from {item.source}"
            if warning not in result.warnings:
                result.warnings.append(warning)
        if (
            item.field
            in (
                *COMMON,
                "captured_at",
                "orientation",
                "camera_make",
                "camera_model",
                "width",
                "height",
            )
            and item.value is not None
        ):
            # Compare aware timestamps by instant. Naive values retain their precision.
            comparable = item.value
            if (
                item.field in DATE_FIELDS
                and isinstance(comparable, str)
                and "T" in comparable
            ):
                stamp = datetime.fromisoformat(comparable)
                if stamp.tzinfo is not None:
                    comparable = stamp.timestamp()
            candidates = values.setdefault(item.field, [])
            if comparable not in candidates:
                candidates.append(comparable)
    result.warnings.extend(
        f"Conflicting values for {field}"
        for field, candidates in values.items()
        if len(candidates) > 1
    )
    result.missing_fields = [field for field in COMMON if field not in values]
    result.quality_version = "1"
