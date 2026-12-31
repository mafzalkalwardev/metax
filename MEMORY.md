# Memory

## Decisions

- 2026-12-31. Package the completed Phase 2 implementation as a private GitHub prerelease. The package version is 0.2.0.
- 2026-12-31. Keep scanning local and use synthetic fixtures in CI.
- 2026-12-31. Keep original metadata and provenance alongside typed observations. Run native parsers in separately supervised processes.

## Stack

Python 3.11+, Typer, Pydantic, SQLite, libmagic, pypdf, Pillow, and defusedxml. These cover the CLI, data model, storage, identification, and Phase 2 native metadata. pytest, Ruff, and mypy cover automated checks.

## Paid later

No paid component is planned for the current CLI.
