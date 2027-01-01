from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, JsonValue


class Status(StrEnum):
    OK = "ok"
    PARTIAL = "partial"
    FAILED = "failed"
    UNSUPPORTED = "unsupported"


class OcrMode(StrEnum):
    AUTO = "auto"
    OFF = "off"
    FORCE = "force"


class Config(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_file_bytes: int = Field(default=256 * 1024 * 1024, gt=0)
    max_parser_bytes: int = Field(default=32 * 1024 * 1024, gt=0)
    worker_timeout_seconds: float = Field(default=60, gt=0, allow_inf_nan=False)
    max_pdf_stream_bytes: int = Field(default=16 * 1024 * 1024, gt=0)
    ocr: OcrMode = OcrMode.AUTO
    ocr_workers: int = Field(default=1, ge=1, le=32)
    ocr_dpi: int = Field(default=200, ge=72, le=600)
    ocr_min_text_chars: int = Field(default=20, ge=1, le=4096)
    max_ocr_pages: int = Field(default=10, ge=1, le=100)
    ocr_timeout_seconds: float = Field(default=30, gt=0, allow_inf_nan=False)
    max_ocr_text_bytes: int = Field(default=128 * 1024, ge=1, le=128 * 1024)
    max_pdf_pages: int = Field(default=500, gt=0)
    max_image_pixels: int = Field(default=25_000_000, gt=0)
    max_zip_members: int = Field(default=2048, gt=0)
    max_zip_bytes: int = Field(default=128 * 1024 * 1024, gt=0)
    max_xml_bytes: int = Field(default=1024 * 1024, gt=0)
    max_detection_chars: int = Field(default=250_000, ge=1, le=1_000_000)
    max_detected_fields: int = Field(default=200, ge=1, le=500)
    max_text_bytes: int = Field(default=2 * 1024 * 1024, gt=0)


class MetadataValue(BaseModel):
    field: str
    value: JsonValue = None
    raw: JsonValue = None
    source: str
    page_number: int | None = Field(default=None, ge=1)
    confidence: float | None = None


class RawResult(BaseModel):
    extractor_name: str
    extractor_version: str
    quality_version: str | None = None
    missing_fields: list[str] = Field(default_factory=list)
    ocr_version: str | None = None
    mime_type: str | None = None
    fields: list[MetadataValue] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


class FileResult(BaseModel):
    path: str
    filename: str
    size_bytes: int | None = None
    sha256: str | None = None
    mime_type: str | None = None
    extension_mismatch: bool | None = None
    fs_modified_at: datetime | None = None
    status: Status = Status.FAILED
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    pipeline_version: str = "0.6.0"
    extracted_at: datetime
    reused: bool = False
    duration_ms: int = 0
    extraction: RawResult | None = None
