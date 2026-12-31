from pathlib import Path

from pypdf import PdfReader, apply_configuration
from pypdf.generic import DictionaryObject

from metax.extractors import RejectedInput
from metax.models import Config, MetadataValue, RawResult


class PdfExtractor:
    name = "pdf"
    version = "1"
    mime_types = frozenset({"application/pdf"})

    def extract(self, path: Path, config: Config) -> RawResult:
        result = RawResult(extractor_name=self.name, extractor_version=self.version)
        limit = config.max_pdf_stream_bytes
        with (
            apply_configuration(
                jbig2dec_binary=None,
                maximum_declared_stream_length=limit,
                array_based_stream_maximum_output_length=limit,
                brotli_maximum_output_length=limit,
                jbig2_maximum_output_length=limit,
                lzw_maximum_output_length=limit,
                run_length_maximum_output_length=limit,
                zlib_maximum_output_length=limit,
                stream_decoding_work_maximum_length=limit * 4,
            ),
            path.open("rb") as stream,
        ):
            reader = PdfReader(stream, strict=True)
            if reader.is_encrypted:
                raise RejectedInput("PDF is encrypted")
            pages = count_pages(reader, config.max_pdf_pages)
            result.fields.append(
                MetadataValue(
                    field="page_count", value=pages, raw=pages, source="pdf_page_tree"
                )
            )
            metadata = reader.metadata
            if metadata is None:
                return result
            fields = {
                "/Title": "title",
                "/Author": "authors",
                "/Subject": "subject",
                "/Keywords": "keywords",
                "/CreationDate": "created_at",
                "/ModDate": "modified_at",
            }
            for key, field in fields.items():
                raw = metadata.get(key)
                if isinstance(raw, str) and raw:
                    result.fields.append(
                        MetadataValue(field=field, raw=raw, source="pdf_info")
                    )
        return result


def count_pages(reader: PdfReader, max_pages: int) -> int:
    pending = [reader.root_object["/Pages"]]
    count = 0
    visited: set[int] = set()
    while pending:
        node = pending.pop().get_object()
        if not isinstance(node, DictionaryObject) or id(node) in visited:
            raise RejectedInput("Invalid PDF page tree")
        visited.add(id(node))
        if len(visited) > max_pages * 4 + 16:
            raise RejectedInput("PDF page tree exceeds node limit")
        node_type = node.get("/Type")
        if node_type == "/Page":
            count += 1
            if count > max_pages:
                raise RejectedInput("PDF exceeds page limit")
        elif node_type == "/Pages":
            declared = node.get("/Count")
            if isinstance(declared, int) and declared > max_pages:
                raise RejectedInput("PDF exceeds page limit")
            children = node.get("/Kids")
            if not isinstance(children, list):
                raise RejectedInput("Invalid PDF page tree")
            if len(pending) + len(children) > max_pages * 4 + 16:
                raise RejectedInput("PDF page tree exceeds node limit")
            pending.extend(children)
        else:
            raise RejectedInput("Invalid PDF page tree")
    return count
