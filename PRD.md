# metax product requirements

## Problem

Reviewers need a consistent way to identify documents and inspect their original metadata without sending input files to a service.

## Users and stories

- A batch operator can scan a folder and find the outcome of every included file.
- A reviewer can trace a field back to its source and see its raw value.
- A batch operator can identify files that could not be parsed and continue scanning the rest of the folder.

## Phase 2 release criteria

- [x] A mixed folder produces SQLite observations for its included files.
- [x] The native format fixtures record provenance and extractor versions.
- [x] A timed-out child process is terminated and its failure is recorded.
- [x] The installed CLI completes a local smoke scan.

## Remaining product work

The source design is PROJECT.md. Phase 3 adds local English OCR for images and scanned PDF pages. Phase 5 adds offline review, export, and corrections. Phase 6 adds restart, retry, bounded parallel scans, and benchmarking. The target batch size of about 100,000 files remains unverified. Hosting a web interface is outside version 1. The CLI requires no paid service or account.
