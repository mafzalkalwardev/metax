# Architecture

`metax.cli` parses scan options and drives discovery. `metax.scanner` checks filesystem entries, hashes file bytes, and identifies MIME types with libmagic. `metax.runner` starts and supervises a subprocess for each selected parser. `metax.worker` creates a bounded temporary copy, checks its hash, and invokes the extractor from `metax.extractors`. The CLI writes observations and run records to SQLite through `metax.storage`.

The parsers emit records defined in `metax.models`. Each field has a source and can include both a raw value and a typed value. Failed observations carry sanitized reasons. Tests in `tests/` create temporary source files and check results, including crashes and timeouts.
