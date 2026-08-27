"""`owners_from_codeowners` moved to `keel.owner` in H7 — telltale and charter need it too, and
CODEOWNERS parsing has nothing ebb-specific in it. Re-export shim, same approach
`apps/ebb/src/ebb/finding.py` already uses for `Finding`'s own move to `keel` in Session 26:
ebb's own test suite passing untouched is the proof nothing here changed behaviourally.

`owner_via_git_blame`/`find_owner` stay here, not in `keel` — only ebb has a reliable
per-occurrence line number to blame; telltale and charter anchor their evidence on a file, not
a line, so git-blame fallback doesn't apply to them.
"""

import subprocess
from pathlib import Path

from keel.owner import owners_from_codeowners

__all__ = ["find_owner", "owner_via_git_blame", "owners_from_codeowners"]


def owner_via_git_blame(path: Path, line: int, repo_root: Path) -> str | None:
    """Fallback when no CODEOWNERS rule matches: the email of whoever last touched this exact
    line, via `git blame`. Returns None (never raises) if the path isn't in a git repo, has no
    history, or git isn't available — a missing owner is a legitimate, common outcome, not an
    error."""
    try:
        result = subprocess.run(
            ["git", "blame", "-L", f"{line},{line}", "--porcelain", "--", str(path)],
            cwd=repo_root,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None

    if result.returncode != 0:
        return None

    for out_line in result.stdout.splitlines():
        if out_line.startswith("author-mail "):
            return out_line.removeprefix("author-mail ").strip("<>")
    return None


def find_owner(path: Path, line: int, repo_root: Path) -> str | None:
    """CODEOWNERS first (an explicit, human-declared ownership decision beats inferred
    history), git blame as fallback. Per specs/ebb.md §2.2: 'Each hit is attributed to an
    owner via CODEOWNERS, then git blame as fallback.'"""
    owners = owners_from_codeowners(path, repo_root)
    if owners:
        return owners[0]
    return owner_via_git_blame(path, line, repo_root)
