# Changelog

## 0.2.0

- Inventory files and record SHA-256 fingerprints, content types, and outcomes in SQLite.
- Extract native PDF, Office, image, text, and email metadata with versioned provenance.
- Enforce parser timeouts and file, page, pixel, compressed-container, XML, and text limits.
- Add synthetic format and failure fixtures, with Python checks in GitHub Actions.

This prerelease covers Phases 1 and 2 of the product design.

## 0.3.0 (local)

- Add local English OCR for images and scanned PDF pages.
- Add OCR modes, page provenance, and configurable recognition limits.

## 0.4.0 (local)

- Normalize native metadata and report invalid, conflicting, and missing values.
- Detect dates, email addresses, URLs, phone numbers, and amounts in bounded
  native text and OCR text with source attribution.

## 0.5.0 (local)

- Add JSON and CSV exports with a structural redaction mode.
- Add an offline HTML review report with escaped values and problem ordering.
- Store manual corrections separately and scope them to the observed content.

## 0.6.0 (local)

- Add bounded parallel extraction and independent OCR concurrency limits.
- Cache completed successful extractions and resume reuse on restart.
- Add failed-path retry, parser coverage, and a local benchmark.
- Load parser dependencies on demand and set the configurable worker timeout to 60 seconds by default.
