# Runbook

## Requirements

Python 3.11 or newer. On Linux or macOS install system libmagic. The Windows installation includes a compatible libmagic package.

## Setup and scan

```text
python -m venv .venv
python -m pip install -e ".[dev]"
metax scan ./inputs --db ./metax.sqlite3
```

Activate the virtual environment before using its Python and CLI. See README.md for PowerShell commands and the config file format.

## Test and build

```text
python -m pytest
python -m ruff check .
python -m ruff format --check .
python -m mypy src
python -m pip wheel --no-deps --wheel-dir dist .
```

## Delivery

Install the wheel using `python -m pip install <wheel>` or install from a repository checkout. Run the CLI on the machine holding the documents. The GitHub release carries the Phase 2 wheel.

## Review and export

```text
metax report --db ./metax.sqlite3 --out ./review.html
metax correct 1 title "Reviewed title" --db ./metax.sqlite3
metax export --db ./metax.sqlite3 --format json --out ./results.json
metax export --db ./metax.sqlite3 --format csv --redact --out ./summary.csv
```

Use the file ID in the HTML report. Use a fresh output filename for each run.
Older scan databases can be read directly and gain the correction table when
opened by a scan or the correction command.

## Restart and benchmark

Rerun the scan against the same SQLite database and settings after interruption.
Use `metax retry --failed --db ./metax.sqlite3` to revisit failed paths only.
Run `python benchmarks/scan.py --files 50 --workers 2` from the repository
with the development dependencies installed.
