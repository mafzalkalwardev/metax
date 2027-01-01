<img src="docs/media/logo.png" alt="metax logo" width="128">

# metax

Local metadata extraction for Python 3.11+. Scan files and directories to record their SHA-256 fingerprints, detected content types, and native metadata in SQLite. The default destination is metax.sqlite3 in the current directory. Results and input snapshots stay on this machine. See PROJECT.md for the full design.

## Install and run

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\metax.exe scan .\inputs --db .\metax.sqlite3
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -m mypy src
```

On Linux or macOS, use .venv/bin and install the system libmagic library (for example, libmagic1 on Debian or libmagic from Homebrew). Keep the database outside the input tree where possible. Its observations can contain private metadata such as email authors and GPS coordinates.

## What Phase 2 records

- PDF page count and document information dictionary fields.
- DOCX, XLSX, and PPTX native core and extended properties from the standard OOXML package parts. The extractor uses bounded ZIP reads and safe XML parsing. It opens no document body, macro, external relationship, or embedded object.
- JPEG, PNG, TIFF, and WebP image size and available EXIF fields from the first frame. Verification uses Pillow's format-specific checks without intentionally decoding all pixel data.
- TXT and Markdown word counts, comma-delimited CSV record counts including the header if present, valid JSON syntax, HTML title and explicit metadata, and email subject, sender, and date headers. The email parser reads only the header block.
- Extractor name, extractor version, raw values, and provenance inside each SQLite observation. Counts and image dimensions are stored as typed values as well. Normalization of other fields follows in Phase 4.

Ambiguous plain-text signatures use a filename hint for CSV, JSON, and EML. JSON and email candidates are checked by their parsers. Plain text and Markdown can be indistinguishable. Text decoding supports UTF-8 and BOM-marked UTF-16 and UTF-32. PDFs with encryption are reported without password attempts. Office documents stored in encrypted OLE containers may be unidentified. PDF XMP-only metadata, content extraction, and embedded items are outside this implementation. Existing Phase 1 SQLite observations remain readable.

## Limits

Each selected parser runs in its own local subprocess using a temporary snapshot whose digest must match inventory. On timeout the scanner kills and waits for the child, records a sanitized failure reason, and continues. Process isolation supplies a termination boundary. It does not impose an OS-level memory cap or filesystem sandbox. The inventory stage remains in the scanner process.

Pass `--config .\scan.json` to override any of these defaults.

```json
{
  "max_file_bytes": 268435456,
  "max_parser_bytes": 33554432,
  "worker_timeout_seconds": 15,
  "max_pdf_stream_bytes": 16777216,
  "max_pdf_pages": 500,
  "max_image_pixels": 25000000,
  "max_zip_members": 2048,
  "max_zip_bytes": 134217728,
  "max_xml_bytes": 1048576,
  "max_text_bytes": 2097152
}
```

The parser result is capped at 1 MiB. ZIP limits check the declared archive size and bound the reads of property XML. Pillow's own decompression guards also apply. Scans run one parser at a time and update the latest observation for each path. Phase 2 scans hash and parse inputs again on a repeat run.

## Dependency licenses

Typer and Pydantic are MIT-licensed. python-magic and the bundled Windows libmagic distribution use BSD-style licenses. pypdf (BSD-3-Clause) reads native PDF metadata. Pillow (MIT-CMU) checks image formats and reads EXIF. defusedxml (PSFL) rejects unsafe Office XML constructs. pytest, Ruff, and mypy are MIT-licensed development tools.

## Project documentation

- [Product requirements](PRD.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Scan workflow](docs/WORKFLOW.md)
- [Runbook](docs/RUNBOOK.md)
- [Changelog](CHANGELOG.md)

## Workflow and demo

![Scan workflow](docs/media/workflow.png)

![SQLite result from a synthetic metax scan](docs/media/sample-scan.png)

[Watch a scan of a synthetic sample](docs/media/demo.mp4).

## License

MIT. See [LICENSE.md](LICENSE.md).

## Maintainer

Muhammad Afzal ([mafzalkalwardev](https://github.com/mafzalkalwardev)).
