from pathlib import Path

from ebb.walk import MAX_FILE_SIZE_BYTES, scan_repo

# is_binary/iter_files themselves are tested at their real home now:
# packages/keel/tests/unit/test_walk.py (Session 10, the extraction session). These tests stay
# here because they're about scan_repo's own wiring — that it actually applies the size cap
# and binary check it inherits from keel.collect.walk, not a retest of that logic itself.


def test_scan_repo_skips_files_over_the_size_cap(tmp_path: Path) -> None:
    small = tmp_path / "small.py"
    small.write_text('MODEL = "gpt-4o-mini"\n')

    big = tmp_path / "big.py"
    padding = "# " + ("x" * (MAX_FILE_SIZE_BYTES + 1))
    big.write_text(f'MODEL = "claude-3-opus-20240229"\n{padding}\n')
    assert big.stat().st_size > MAX_FILE_SIZE_BYTES

    matches = list(scan_repo(tmp_path))

    assert [m.matched_text for m in matches] == ["gpt-4o-mini"]


def test_scan_repo_skips_binary_files_even_with_a_registered_extension(tmp_path: Path) -> None:
    # A .py file that is actually binary — magic-byte/null-byte detection must win over the
    # extension-based detector lookup.
    fake_binary_py = tmp_path / "weird.py"
    fake_binary_py.write_bytes(b"\x89PNG\r\n\x1a\nMODEL = gpt-4o-mini embedded in binary bytes")

    matches = list(scan_repo(tmp_path))

    assert matches == []
