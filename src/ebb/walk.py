from collections.abc import Iterator
from pathlib import Path

from keel.collect.walk import MAX_FILE_SIZE_BYTES, is_binary, iter_files

from ebb.detect.base import RawMatch
from ebb.detect.registry import get_detector

_SNIFF_BYTES = 8192

__all__ = ["MAX_FILE_SIZE_BYTES", "is_binary", "iter_files", "scan_repo"]


def scan_repo(root: Path) -> Iterator[RawMatch]:
    """Walks `root` and runs every registered detector against every file it applies to.
    Streaming end to end: one file's bytes exist in memory at a time, never the whole tree.

    is_binary/iter_files/MAX_FILE_SIZE_BYTES moved to keel.collect.walk in Session 10 (the
    extraction session) — telltale had copied them verbatim in Session 9. Re-exported here
    (see __all__) so `from ebb.walk import iter_files` etc. still works for anything that
    imported them from this module before the move."""
    for path in iter_files(root):
        detector = get_detector(path)
        if detector is None:
            continue

        try:
            if path.stat().st_size > MAX_FILE_SIZE_BYTES:
                continue
            raw = path.read_bytes()
        except OSError:
            continue

        if is_binary(raw[:_SNIFF_BYTES]):
            continue

        content = raw.decode("utf-8", errors="replace")
        yield from detector(path, content)
