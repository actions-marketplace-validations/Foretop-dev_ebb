"""Scores `classify_usage_role` against `tests/usage_role_manifest.yaml`, the same discipline
`test_golden_corpus.py` already uses for detection: hand-labelled ground truth, exact-match
accuracy against a floor, never lowered to make a failing case pass.

Two fixture groups are deliberately excluded here and covered by dedicated tests instead
(`test_triage_role.py`): `notebook/` (cell-relative line numbers don't mean the same thing as
every other format's file-relative ones) and `override/` (its expected result depends on a
`.foretop/usage-roles.yaml` file being present, the thing under test).
"""

from collections import Counter
from pathlib import Path

import yaml

from ebb.finding import Confidence
from ebb.triage_role import UsageRole, classify_usage_role

FIXTURES_DIR = (Path(__file__).resolve().parents[1] / "usage_role_fixtures").resolve()
MANIFEST_PATH = Path(__file__).resolve().parents[1] / "usage_role_manifest.yaml"

# A classifier this small, scored against a hand-built corpus this small, should be exactly
# right — the floor exists so a genuine future ambiguity doesn't block CI, not to paper over a
# systematic miss today.
ACCURACY_FLOOR = 1.0


def _load_manifest() -> list[dict[str, object]]:
    entries = yaml.safe_load(MANIFEST_PATH.read_text(encoding="utf-8")) or []
    assert isinstance(entries, list)
    return entries


def test_classifier_meets_the_accuracy_floor_on_the_corpus() -> None:
    entries = _load_manifest()
    assert len(entries) >= 20, "sanity check: did the manifest load correctly?"

    correct = 0
    misses: list[str] = []
    role_counts: Counter[str] = Counter()
    for entry in entries:
        role_counts[str(entry["usage_role"])] += 1
        role, confidence = classify_usage_role(
            repo_root=FIXTURES_DIR,
            source_uri=str(entry["path"]),
            line=int(entry["line"]),  # type: ignore[call-overload]
            matched_text=str(entry["matched_text"]),
        )
        expected_role = UsageRole(entry["usage_role"])
        expected_confidence = Confidence(entry["confidence"])
        if role is expected_role and confidence is expected_confidence:
            correct += 1
        else:
            misses.append(
                f"{entry['path']}:{entry['line']} — expected "
                f"({expected_role.value}, {expected_confidence.value}), got "
                f"({role.value}, {confidence.value})"
            )

    accuracy = correct / len(entries)
    assert accuracy >= ACCURACY_FLOOR, (
        f"accuracy {accuracy:.3f} < floor {ACCURACY_FLOOR}\n" + "\n".join(misses)
    )
    # Every UsageRole should have at least one real corpus case — a category with zero
    # coverage would mean this test could pass while that whole branch silently bit-rotted.
    covered = set(role_counts)
    all_roles = {r.value for r in UsageRole}
    missing = all_roles - covered
    assert not missing, f"usage roles with zero corpus coverage: {missing}"
