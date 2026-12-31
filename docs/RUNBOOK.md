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
