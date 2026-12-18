"""Capture artifacts on disk. Owner: P1.

Layout (design.md): <root>/<capture_id>/samples.ndjson and summary.json.
Each file is written to a temp file in the same folder, then renamed over
the final name with os.replace(). A rename inside one folder is atomic:
a reader sees the old file or the new one, never half a file.
mkstemp creates files 0o600. Each capture folder is made 0o700 (owner-only);
parent folders such as --out use the default umask.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import TextIO

from tachyonpulse.contracts import CaptureSummary, StackSample, to_json_dict

DEFAULT_ROOT = Path("artifacts")
SAMPLES_FILE = "samples.ndjson"
SUMMARY_FILE = "summary.json"
_CAPTURE_ID = re.compile(r"[0-9a-f]{32}")  # uuid4().hex, nothing else


def _atomic_write(path: Path, write: Callable[[TextIO], None]) -> None:
    """Call write(f) on a temp file, then rename it to path. All or nothing."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            write(f)
            f.flush()
            os.fsync(f.fileno())  # force bytes to disk before rename
        os.replace(tmp, path)
    except BaseException:  # catches Ctrl-C too: no temp files left
        Path(tmp).unlink(missing_ok=True)
        raise


class ProfileStore:
    def __init__(self, root: Path | str = DEFAULT_ROOT) -> None:
        self.root = Path(root)

    def capture_dir(self, capture_id: str) -> Path:
        # capture_id becomes part of a path: hex only, so "../x" cannot escape root
        if not _CAPTURE_ID.fullmatch(capture_id):
            raise ValueError(f"invalid capture_id: {capture_id!r}")
        return self.root / capture_id

    def _ensure_dir(self, capture_id: str) -> Path:
        d = self.capture_dir(capture_id)
        d.mkdir(mode=0o700, parents=True, exist_ok=True)
        return d

    def write_samples(self, capture_id: str, samples: Iterable[StackSample]) -> int:
        """Stream samples into samples.ndjson, one JSON object per line. Returns count."""
        path = self._ensure_dir(capture_id) / SAMPLES_FILE
        count = 0

        def write(f: TextIO) -> None:
            nonlocal count
            for s in samples:
                f.write(json.dumps(to_json_dict(s), separators=(",", ":")) + "\n")
                count += 1

        _atomic_write(path, write)
        return count

    def write_summary(self, summary: CaptureSummary) -> Path:
        path = self._ensure_dir(summary.capture_id) / SUMMARY_FILE
        _atomic_write(path, lambda f: json.dump(to_json_dict(summary), f, indent=2))
        return path

    def read_samples(self, capture_id: str) -> Iterator[dict]:
        with open(self.capture_dir(capture_id) / SAMPLES_FILE, encoding="utf-8") as f:
            for line in f:
                yield json.loads(line)

    def read_summary(self, capture_id: str) -> dict:
        with open(self.capture_dir(capture_id) / SUMMARY_FILE, encoding="utf-8") as f:
            return json.load(f)
