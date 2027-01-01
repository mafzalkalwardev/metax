"""Support an in-process coverage pass for the parser code."""

import os
import subprocess
from pathlib import Path

import pytest

from metax import runner
from metax.worker import WorkerRequest, run


@pytest.fixture(autouse=True)
def trace_worker_in_process(monkeypatch: pytest.MonkeyPatch) -> None:
    if not os.environ.get("METAX_TEST_INSTRUMENTED"):
        return

    run_child = subprocess.run
    parser_command = runner.COMMAND

    def traced(command, *args, **options):
        if not isinstance(command, list) or tuple(command[:-1]) != parser_command:
            return run_child(command, *args, **options)
        directory = Path(command[-1])
        request = WorkerRequest.model_validate_json(options["input"])
        response = run(request, directory)
        (directory / "result.json").write_text(
            response.model_dump_json(), encoding="utf-8"
        )
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", traced)
