from pathlib import Path
from typing import Protocol

from metax.models import Config, RawResult


class Extractor(Protocol):
    name: str
    version: str
    mime_types: frozenset[str]

    def extract(self, path: Path, config: Config) -> RawResult: ...
