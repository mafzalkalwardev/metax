from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, JsonValue


class Status(StrEnum):
    OK = "ok"
    PARTIAL = "partial"
    FAILED = "failed"
    UNSUPPORTED = "unsupported"


class Config(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_file_bytes: int = Field(default=256 * 1024 * 1024, gt=0)
    max_parser_bytes: int = Field(default=32 * 1024 * 1024, gt=0)
    worker_timeout_seconds: float = Field(default=15, gt=0, allow_inf_nan=False)
    max_pdf_stream_bytes: int = Field(default=16 * 1024 * 1024, gt=0)
    max_pdf_pages: int = Field(default=500, gt=0)
    max_image_pixels: int = Field(default=25_000_000, gt=0)
    max_zip_members: int = Field(default=2048, gt=0)
    max_zip_bytes: int = Field(default=128 * 1024 * 1024, gt=0)
    max_xml_bytes: int = Field(default=1024 * 1024, gt=0)
    max_text_bytes: int = Field(default=2 * 1024 * 1024, gt=0)


class MetadataValue(BaseModel):
    field: str
    value: JsonValue = None
    raw: JsonValue = None
    source: str
    confidence: float | None = None


class RawResult(BaseModel):
    extractor_name: str
    extractor_version: str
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
    pipeline_version: str = "0.2.0"
    extracted_at: datetime
    duration_ms: int = 0
    extraction: RawResult | None = None
