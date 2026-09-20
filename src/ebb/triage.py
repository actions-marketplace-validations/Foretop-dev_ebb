"""Groups ebb's flat `Finding` list into `keel.triage.IssueGroup`s, one per real model-retirement
problem rather than one per occurrence — the fix for "888 unknown" and "13 rows that are really
5 models" reading as thirteen separate, equally-alarming problems.

Pure post-processing: `build_triage` never re-scans, re-detects, or changes a single `Finding`.
It re-runs `registry.resolve()` per finding (the exact same pure lookup `build_findings.py`
already did) only to recover `provider`/`replacement_id` for the group fingerprint and display —
`Finding` itself doesn't carry those as structured fields, only `deadline` (the resolved
`shutdown_at`) and `subject` (the canonical id). Re-deriving from the same registry is
deterministic and explainable; regex-parsing them back out of `detail_md`'s rendered markdown
(what `scripts/build-case-studies.py` had to resort to for telltale's coverage summary) is
exactly the fragility this redesign replaces.
"""

from collections import defaultdict
from pathlib import Path

from keel.finding import parse_locator
from keel.triage import IssueGroup, Lane, OccurrenceRef, TriageResult, make_fingerprint

from ebb.finding import Confidence, Finding, ProductCode, Verdict
from ebb.registry.loader import Registry
from ebb.registry.resolve import Resolved, resolve
from ebb.triage_role import UsageRole, classify_usage_role

_ACTIONABLE_ROLES = (UsageRole.INVOCATION, UsageRole.CONFIGURATION, UsageRole.CATALOG)
"""Verdict + one of these (at PROBABLE-or-better confidence) is what makes a group act_now/plan
rather than inventory — a model that's only ever referenced from a catalog table, a hardcoded
default, or an actual call site is worth a human's attention; one that's only ever referenced
from a docstring example, a test fixture, or vendored code is not, regardless of verdict."""

_INVENTORY_ROLES = (
    UsageRole.HISTORICAL_CATALOG,
    UsageRole.DOCUMENTATION,
    UsageRole.TEST_FIXTURE,
    UsageRole.GENERATED_VENDOR,
)

# Priority order for naming *the* usage role in a group's reason string, when a group mixes
# more than one actionable role across its occurrences — invocation is the most concrete claim
# ("this code calls it"), catalog the least ("this code could offer it").
_ACTIONABLE_PRIORITY = (UsageRole.INVOCATION, UsageRole.CONFIGURATION, UsageRole.CATALOG)


def _resolve_provider_and_replacement(finding: Finding, registry: Registry) -> tuple[str, str]:
    resolution = resolve(finding.subject, registry)
    if not isinstance(resolution, Resolved):
        return "unknown", "-"
    entry = resolution.entry
    return entry.provider.value, entry.replacement_id or "-"


def _provenance(finding: Finding, registry: Registry) -> dict[str, str]:
    """Where this retirement date came from, and when a human last checked it.

    Both are hard requirements on every registry entry already (the loader refuses a record
    missing either), but neither reached the hosted issue page: a reader saw "retires
    2026-10-23" with no way to check the claim. A date whose origin cannot be verified is an
    assertion, not evidence, and this product's whole argument is that it does not assert.
    """
    resolution = resolve(finding.subject, registry)
    if not isinstance(resolution, Resolved):
        return {}
    entry = resolution.entry
    provenance = {"source_url": entry.source_url}
    if entry.verified_at:
        provenance["verified_at"] = entry.verified_at.isoformat()
    return provenance


def _occurrence_ref(finding: Finding, usage_role: UsageRole) -> OccurrenceRef:
    evidence = finding.evidence[0]
    return OccurrenceRef(
        finding_identity=finding.identity,
        source_uri=evidence.source_uri,
        locator=evidence.locator,
        excerpt=evidence.excerpt,
        context=usage_role.value,
    )


def _group_lane_and_reason(
    verdict: Verdict, deadline_text: str, occurrences: list[tuple[UsageRole, Confidence]]
) -> tuple[Lane, str, Confidence | None]:
    if verdict is Verdict.UNKNOWN:
        return Lane.REVIEW, "not in the retirement registry", None
    if verdict is Verdict.CLEAR:
        return Lane.INVENTORY, "actively supported, no retirement date announced", None

    verb = "retired" if verdict is Verdict.BREAK else "retires"
    confident_actionable = [
        (role, confidence)
        for role, confidence in occurrences
        if role in _ACTIONABLE_ROLES and confidence != Confidence.AMBIGUOUS
    ]
    if confident_actionable:
        roles = [role for role, _confidence in confident_actionable]
        best_role = next((r for r in _ACTIONABLE_PRIORITY if r in roles), roles[0])
        lane = Lane.ACT_NOW if verdict is Verdict.BREAK else Lane.PLAN
        lane_label = "Act now" if lane is Lane.ACT_NOW else "Plan"
        # PROBABLE if any deciding occurrence is only PROBABLE, else every one is CERTAIN —
        # the weakest link, not the strongest, is what a downstream consumer needs to know
        # before repeating this group's lane as a confident claim (see build-case-studies.py's
        # "don't claim an actionable Ebb count until usage-role confidence is probable-or-better"
        # guard, which reads this field directly rather than re-deriving it).
        worst_confidence = (
            Confidence.PROBABLE
            if any(c is Confidence.PROBABLE for _r, c in confident_actionable)
            else Confidence.CERTAIN
        )
        return (
            lane,
            f"{lane_label} · {verb} {deadline_text} · {best_role.value} reference",
            worst_confidence,
        )

    if all(role in _INVENTORY_ROLES for role, _confidence in occurrences):
        only_role = occurrences[0][0].value
        return (
            Lane.INVENTORY,
            f"{verb} {deadline_text} · {only_role} only, no active runtime use found",
            None,
        )

    # Neither a confident actionable role nor a clean inventory shape — the usage context
    # itself is what's unclear, not just the model's registry status. Floored to review rather
    # than guessed into either bucket, per the "never silently promote off a guess" rule.
    return Lane.REVIEW, f"{verb} {deadline_text} · usage context unclear", None


def build_triage(findings: list[Finding], *, registry: Registry, repo_root: Path) -> TriageResult:
    by_fingerprint: dict[str, list[Finding]] = defaultdict(list)
    meta: dict[str, tuple[str, str]] = {}

    for finding in findings:
        provider, replacement_id = _resolve_provider_and_replacement(finding, registry)
        deadline_key = finding.deadline.isoformat() if finding.deadline else "-"
        fingerprint = make_fingerprint(
            "ebb", finding.subject, provider, deadline_key, replacement_id
        )
        by_fingerprint[fingerprint].append(finding)
        meta[fingerprint] = (provider, replacement_id)

    groups: list[IssueGroup] = []
    for fingerprint, group_findings in by_fingerprint.items():
        provider, replacement_id = meta[fingerprint]
        classified = [
            (
                finding,
                *classify_usage_role(
                    repo_root=repo_root,
                    source_uri=finding.evidence[0].source_uri,
                    line=parse_locator(finding.evidence[0].locator)[0] or 0,
                    matched_text=finding.evidence[0].excerpt or "",
                ),
            )
            for finding in group_findings
        ]
        first = group_findings[0]
        deadline_text = first.deadline.isoformat() if first.deadline else "no date on record"
        lane, reason, confidence = _group_lane_and_reason(
            first.verdict, deadline_text, [(role, conf) for _f, role, conf in classified]
        )
        attributes = {"provider": provider}
        if replacement_id != "-":
            attributes["replacement_id"] = replacement_id
        attributes.update(_provenance(first, registry))
        if confidence is not None:
            attributes["usage_role_confidence"] = confidence.value

        groups.append(
            IssueGroup(
                fingerprint=fingerprint,
                product=ProductCode.EBB,
                label=first.subject,
                lane=lane,
                reason=reason,
                occurrence_count=len(group_findings),
                context_count=len({role for _f, role, _c in classified}),
                occurrences=[_occurrence_ref(f, role) for f, role, _c in classified],
                deadline=first.deadline,
                attributes=attributes,
            )
        )

    return TriageResult(product=ProductCode.EBB, groups=groups, observations=len(findings))
