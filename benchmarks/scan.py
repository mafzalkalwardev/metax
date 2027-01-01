"""Measure cold and repeated scans of a generated local text corpus."""

import argparse
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep

import psutil


def measure(root: Path, count: int, workers: int) -> None:
    command = [
        sys.executable,
        "-c",
        "from metax.cli import app; app()",
        "scan",
        str(root / "inputs"),
        "--db",
        str(root / "index.sqlite3"),
        "--ocr",
        "off",
        "--workers",
        str(workers),
    ]
    started = monotonic()
    peak = 0
    with subprocess.Popen(command) as job:
        process = psutil.Process(job.pid)
        while job.poll() is None:
            try:
                processes = [process, *process.children(recursive=True)]
            except psutil.NoSuchProcess:
                break
            total = 0
            for worker in processes:
                try:
                    total += worker.memory_info().rss
                except psutil.NoSuchProcess:
                    continue
            peak = max(peak, total)
            sleep(0.02)
        if job.wait():
            raise SystemExit(job.returncode)
    elapsed = monotonic() - started
    print(
        f"{count / elapsed * 60:.0f} files/min; {elapsed:.2f} s; {peak / 2**20:.1f} MiB sampled aggregate peak RSS"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files", type=int, default=50)
    parser.add_argument("--workers", type=int, default=2)
    args = parser.parse_args()
    if args.files < 1 or not 1 <= args.workers <= 32:
        parser.error("Use a positive file count and 1–32 workers.")
    with TemporaryDirectory(prefix="metax-benchmark-") as temporary:
        root = Path(temporary)
        inputs = root / "inputs"
        inputs.mkdir()
        for index in range(args.files):
            (inputs / f"sample-{index}.txt").write_text(
                f"Synthetic input number {index}.\n", encoding="utf-8"
            )
        for label in ("cold", "repeat"):
            print(label, flush=True)
            measure(root, args.files, args.workers)


if __name__ == "__main__":
    main()
