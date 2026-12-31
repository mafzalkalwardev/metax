from pathlib import Path
from xml.etree.ElementTree import Element
from zipfile import ZipFile

from defusedxml.ElementTree import fromstring

from metax.extractors import RejectedInput
from metax.models import Config, MetadataValue, RawResult

CONTENT_TYPES = {
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}
DC = "{http://purl.org/dc/elements/1.1/}"
TERMS = "{http://purl.org/dc/terms/}"
CORE = "{http://schemas.openxmlformats.org/package/2006/metadata/core-properties}"
TYPES = "{http://schemas.openxmlformats.org/package/2006/content-types}"
APP = "{http://schemas.openxmlformats.org/officeDocument/2006/extended-properties}"


class OfficeExtractor:
    name = "office"
    version = "1"
    mime_types = frozenset(CONTENT_TYPES.values())

    def extract(self, path: Path, config: Config) -> RawResult:
        result = RawResult(extractor_name=self.name, extractor_version=self.version)
        with ZipFile(path) as archive:
            members = archive.infolist()
            if len(members) > config.max_zip_members:
                raise RejectedInput("Office archive exceeds member limit")
            if sum(member.file_size for member in members) > config.max_zip_bytes:
                raise RejectedInput("Office archive exceeds decompressed size limit")
            names = {member.filename for member in members}
            if len(names) != len(members):
                raise RejectedInput("Office archive has duplicate members")
            if "[Content_Types].xml" not in names:
                return result
            manifest = read_xml(archive, "[Content_Types].xml", config)
            if manifest.tag != f"{TYPES}Types":
                raise RejectedInput("Invalid Office content types manifest")
            office_types = set()
            for part in manifest.findall(f"{TYPES}Override"):
                mime = CONTENT_TYPES.get(part.get("ContentType", ""))
                if mime is not None:
                    name = part.get("PartName", "")
                    if name.removeprefix("/") not in names:
                        raise RejectedInput("Office main document part is missing")
                    office_types.add(mime)
            if not office_types:
                return result
            if len(office_types) != 1:
                raise RejectedInput("Office manifest declares multiple document types")
            result.mime_type = office_types.pop()
            if any(member.flag_bits & 1 for member in members):
                raise RejectedInput("Office archive is encrypted")

            if "docProps/core.xml" in names:
                core = read_xml(archive, "docProps/core.xml", config)
                properties = {
                    f"{DC}title": "title",
                    f"{DC}creator": "authors",
                    f"{DC}subject": "subject",
                    f"{DC}language": "language",
                    f"{CORE}keywords": "keywords",
                    f"{TERMS}created": "created_at",
                    f"{TERMS}modified": "modified_at",
                }
                add_properties(result, core, properties, "office_core")
            if "docProps/app.xml" in names:
                extended = read_xml(archive, "docProps/app.xml", config)
                properties = {
                    f"{APP}Pages": "page_count",
                    f"{APP}Words": "word_count",
                    f"{APP}Slides": "slide_count",
                }
                add_properties(result, extended, properties, "office_extended")
        return result


def read_xml(archive: ZipFile, name: str, config: Config) -> Element:
    if archive.getinfo(name).file_size > config.max_xml_bytes:
        raise RejectedInput("Office XML part exceeds size limit")
    with archive.open(name) as stream:
        content = stream.read(config.max_xml_bytes + 1)
    if len(content) > config.max_xml_bytes:
        raise RejectedInput("Office XML part exceeds size limit")
    root: Element = fromstring(content, forbid_dtd=True)
    return root


def add_properties(
    result: RawResult, root: Element, properties: dict[str, str], source: str
) -> None:
    for tag, field in properties.items():
        for element in root.findall(tag):
            if element.text:
                result.fields.append(
                    MetadataValue(field=field, raw=element.text, source=source)
                )
