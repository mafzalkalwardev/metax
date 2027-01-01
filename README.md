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
  "worker_timeout_seconds": 60,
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

## Local OCR

Install Tesseract 5 and its English language data. On Windows, one option is
`winget install --id UB-Mannheim.TesseractOCR --exact`. Add the installation
directory to PATH for the current shell if needed.

```powershell
$env:Path = "C:\Program Files\Tesseract-OCR;$env:Path"
tesseract --list-langs
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\metax.exe scan .\inputs --db .\metax.sqlite3 --ocr auto
```

On Debian or Ubuntu install `tesseract-ocr` and `tesseract-ocr-eng`. Verify
that `eng` appears in `tesseract --list-langs`. Use `--ocr off` for native-only
scans. The CLI flag overrides the local JSON config. The default is `auto`,
which OCRs images and PDF pages with fewer than 20 non-whitespace characters
in the first 4,096 embedded characters. Use `--ocr force` for PDF pages that
already contain text. Images use their first frame.

OCR rendering uses the native worker timeout and the existing pixel and PDF
page limits. Config keys `ocr_dpi` (200), `max_ocr_pages` (10 per file),
`ocr_timeout_seconds` (30 per file), and `max_ocr_text_bytes` (128 KiB) bound
the work and output. Recognition runs through the local Tesseract executable.
Successful OCR records raw text with the one-based page number and
`tesseract` provenance. The text-only engine call does not supply confidence
scores. Missing Tesseract or a recognition error yields a warning and
preserves native fields. Image and PDF snapshots and rendered pages are stored
temporarily on the local machine. OCR text can contain sensitive material and
is stored in SQLite rather than printed.

pypdfium2 (BSD-3-Clause and Apache-2.0 with bundled dependency notices) renders
PDF pages. pytesseract and Tesseract are Apache-2.0.

## Metadata quality and rule-based detection

Each SQLite observation keeps the extractor's raw value and source alongside
its normalized value. Phase 4 normalizes textual metadata, keyword lists,
language tags, timestamps, counts, dimensions, orientation, and GPS
components. Dates keep their supplied precision and timezone. Filesystem
dates stay in the inventory. GPS degrees are unsigned components with
separately recorded hemisphere references. Invalid values keep their raw value
and get a warning. Conflicting normalized values stay visible with their
sources. Missing common fields are listed in `extraction.missing_fields` and
do not by themselves make a scan partial.

The rules detect ISO calendar dates, ASCII mailbox addresses, HTTP(S) URLs,
formatted international and North American phone numbers, and amounts with a
supported currency code or symbol. Dates outside 1900–2100 are flagged.
A symbol such as `$` remains a symbol. Amounts are decimal strings, so currency
values avoid floating-point rounding. Matches have no inferred confidence.

Rules scan bounded PDF page text, first-frame or PDF-page OCR, standard Office
document/worksheet/slide text, the preferred email body, HTML text, JSON string
values, and text/Markdown/CSV input. Custom OOXML part locations, formulas,
attachments, scripts, and external links are not evaluated. Patterns do not
interpret locale-dependent dates, internationalized email addresses, or
arbitrary phone formats. Stored detections can contain sensitive information.

The local JSON config accepts `max_detection_chars` (250,000 characters across
native content per file) and `max_detected_fields` (200 distinct matches across
native content and OCR). OCR uses its existing byte budget. A reached limit
produces a sanitized warning. Fixture tests use synthetic data. Phase 4 adds
no dependencies.

## Export, review, and correct

```powershell
.\.venv\Scripts\metax.exe report --db .\metax.sqlite3 --out .\review.html
.\.venv\Scripts\metax.exe correct 1 title "Reviewed title" --db .\metax.sqlite3
.\.venv\Scripts\metax.exe export --db .\metax.sqlite3 --format json --out .\results.json
.\.venv\Scripts\metax.exe export --db .\metax.sqlite3 --format csv --redact --out .\summary.csv
```

The offline HTML report lists failed and partial files first and shows file
IDs, diagnostics, extracted values, and manual corrections. Generate a new
report after making corrections. Each output command requires a new filename
and publishes the completed file only after rendering succeeds.

Normal JSON exports contain a file ID, its original observation, and its
corrections. CSV has inventory, extracted, and correction rows keyed by file
ID. Correction rows indicate whether they apply, and extracted rows indicate
whether an active correction supersedes them. CSV cells that could start a
spreadsheet formula receive an apostrophe prefix. For exact unmodified values
use JSON.

A correction applies to a metadata field on a particular file ID and SHA-256.
It supersedes extracted candidates for that field in review without changing
their raw or normalized values. Rescans preserve corrections. If the file
content changes, its old corrections become inactive. If the previous bytes
return to that same file ID, the corresponding corrections apply again.
A later explicit correction to the same field and content replaces that
manual value alone. GPS corrections use a JSON object with signed
`latitude` and `longitude` values. Run `metax correct --help` for command syntax.
Files whose scans could not establish a content hash cannot be corrected.

The `--redact` flag exports a structural summary. It retains IDs, scan
statuses, sizes, diagnostic counts, correction counts, and selected numeric
metadata. Only structural data appears in this view. The summary omits
paths, hashes, diagnostic text, extracted text, GPS, contact details, and
free-text corrections. File IDs and sizes may still be linkable to another
dataset. Standard exports and the HTML report contain potentially sensitive
local data. Reports are generated with Jinja2 (BSD-3-Clause).

## Parallel scans, restart, and retry

```powershell
.\.venv\Scripts\metax.exe scan .\inputs --db .\metax.sqlite3 --workers 4 --ocr auto
.\.venv\Scripts\metax.exe retry --failed --db .\metax.sqlite3 --workers 2
```

The scanner bounds queued files by the worker count, supervises one parser
subprocess per active extraction, and serializes SQLite writes. Local config
`ocr_workers` limits concurrent Tesseract recognition and defaults to one.

Restart an interrupted scan with the same arguments and database. The scanner
walks and hashes inputs again. Successful observations already committed in
SQLite reuse their extracted fields when the hash, pipeline version, MIME
routing, extension, extraction settings, and Tesseract executable identity
match. Failed and partial observations are attempted again. A restart creates
a new run record, and any prior interrupted run remains marked unfinished.
Use a fresh database if replacing Tesseract language data in place and you
need to regenerate existing OCR. The cache has no automatic eviction.

`retry --failed` revisits failed paths using the most recent run's config.
Unchanged results and cached duplicates expose `reused` in JSON observations.
Corrections remain scoped to file ID and content hash.

### Coverage and benchmark

```powershell
$env:METAX_TEST_INSTRUMENTED = "1"
.\.venv\Scripts\python.exe -m coverage run -m pytest -q
.\.venv\Scripts\python.exe -m coverage report --fail-under=80
.\.venv\Scripts\python.exe benchmarks/scan.py --files 50 --workers 2
```

The optional coverage pass calls ordinary parser fixtures in-process to
measure parser code. Crash and timeout fixtures still launch real children. The benchmark generates unique synthetic text fixtures and measures throughput
and sampled aggregate process-tree RSS for cold and repeated scans. OCR is off
for this workload. RSS can count shared memory in multiple processes.
Coverage.py (Apache-2.0) measures Python coverage.
psutil (BSD-3-Clause) samples process memory for the benchmark. Both are
development dependencies.
