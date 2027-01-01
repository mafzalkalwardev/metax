# Architecture

`metax.cli` parses scan options and drives discovery. `metax.scanner` checks filesystem entries, hashes file bytes, and identifies MIME types with libmagic. `metax.runner` starts and supervises a subprocess for each selected parser. `metax.worker` creates a bounded temporary copy, checks its hash, and invokes the extractor from `metax.extractors`. The CLI writes observations and run records to SQLite through `metax.storage`.

The parsers emit records defined in `metax.models`. Each field has a source and can include both a raw value and a typed value. Failed observations carry sanitized reasons. Tests in `tests/` create temporary source files and check results, including crashes and timeouts.

For OCR-enabled scans, the parser worker prepares bounded raster inputs in
its temporary directory. The scanner then supervises local Tesseract
recognition and attaches page-located raw text before writing the observation.
This gives recognition its own time budget. PDF text probing and rendering
remain subject to the parser subprocess timeout.

The worker applies bounded content rules and returns only matches alongside
the native metadata. OCR matches are added after local recognition with their
page numbers. The scanner then normalizes and validates the extracted values
before persistence, leaving the raw values and provenance intact.

Review queries read the latest observations and per-file correction rows from
one SQLite snapshot. A correction is keyed by file ID, content hash, and
field. The review layer derives whether it applies to the current observation.
Output code streams JSON, formula-safe CSV, or an autoescaped offline HTML
template and publishes the completed file under a new path.

The pipeline coordinates a bounded batch of supervised parser processes.
The scanner thread owns the SQLite writer. Successful results are cached in
the same transaction as their file observations. Restarting a scan can
therefore reuse committed results even if its original run was interrupted.
A separate semaphore limits concurrent Tesseract invocations.
