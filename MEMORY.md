# Memory

## Decisions

- 2026-12-31. Package the completed Phase 2 implementation as a private GitHub prerelease. The package version is 0.2.0.
- 2026-12-31. Keep scanning local and use synthetic fixtures in CI.
- 2026-12-31. Keep original metadata and provenance alongside typed observations. Run native parsers in separately supervised processes.

## Stack

Python 3.11+, Typer, Pydantic, SQLite, libmagic, pypdf, Pillow, and defusedxml. These cover the CLI, data model, storage, identification, and Phase 2 native metadata. pytest, Ruff, and mypy cover automated checks.

## Paid later

No paid component is planned for the current CLI.

## Phase 3

- Use PDFium to probe embedded PDF text and render bounded pages in the parser
  subprocess. Use the local Tesseract executable for English recognition.
- Keep raw OCR text and a one-based page locator alongside native metadata.

## Phase 4

- Keep ambiguous dates and currency symbols from acquiring inferred values.
  Keep invalid or conflicting raw candidates with explicit diagnostics.
- Cap native text inspection and stored matches. Scan OCR text under its
  separate recognition budget.

## Phase 5

- Scope corrections to the file ID and content hash so replacement files do
  not inherit corrections. Retain inactive corrections for review.
- Use structural allowlisting for redaction and publish output only after it
  is fully written.

## Phase 6

- Use a single SQLite writer and commit each observation with any new cache entry.
- Rehash on restart before reusing successful extraction results.
- Cap concurrent OCR independently from parser scheduling.
