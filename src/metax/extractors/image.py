from pathlib import Path
from typing import ClassVar
from warnings import catch_warnings, simplefilter

from PIL import Image
from pydantic import JsonValue

from metax.extractors import RejectedInput
from metax.models import Config, MetadataValue, RawResult


class ImageExtractor:
    name = "image"
    version = "1"
    formats: ClassVar[dict[str, str]] = {
        "JPEG": "image/jpeg",
        "PNG": "image/png",
        "TIFF": "image/tiff",
        "WEBP": "image/webp",
    }
    mime_types = frozenset(formats.values())

    def extract(self, path: Path, config: Config) -> RawResult:
        result = RawResult(extractor_name=self.name, extractor_version=self.version)
        with catch_warnings():
            simplefilter("error", Image.DecompressionBombWarning)
            try:
                with Image.open(path, formats=list(self.formats)) as image:
                    self.read_metadata(image, config, result)
                with Image.open(path, formats=list(self.formats)) as image:
                    image.verify()
            except (Image.DecompressionBombError, Image.DecompressionBombWarning):
                raise RejectedInput("Image exceeds pixel limit") from None
        return result

    def read_metadata(
        self, image: Image.Image, config: Config, result: RawResult
    ) -> None:
        if image.width * image.height > config.max_image_pixels:
            raise RejectedInput("Image exceeds pixel limit")
        if image.format:
            result.mime_type = self.formats[image.format]
        for field, dimension in (("width", image.width), ("height", image.height)):
            result.fields.append(
                MetadataValue(
                    field=field, value=dimension, raw=dimension, source="image_header"
                )
            )

        exif = image.getexif()
        for tag, field in (
            (271, "camera_make"),
            (272, "camera_model"),
            (274, "orientation"),
        ):
            value = exif.get(tag)
            if isinstance(value, (str, int)) and value != "":
                result.fields.append(
                    MetadataValue(field=field, raw=value, source="exif_ifd0")
                )
        details = exif.get_ifd(34665)
        captured = details.get(36867) or exif.get(36867)
        if isinstance(captured, str) and captured:
            result.fields.append(
                MetadataValue(
                    field="captured_at", raw=captured, source="exif_datetime_original"
                )
            )
        gps = exif.get_ifd(34853)
        coordinate: JsonValue
        for tag, label in (
            (1, "latitude_ref"),
            (2, "latitude"),
            (3, "longitude_ref"),
            (4, "longitude"),
        ):
            value = gps.get(tag)
            if isinstance(value, str):
                coordinate = value
            elif isinstance(value, tuple):
                coordinate = [str(part) for part in value]
            else:
                continue
            result.fields.append(
                MetadataValue(field="gps", raw={label: coordinate}, source="exif_gps")
            )
