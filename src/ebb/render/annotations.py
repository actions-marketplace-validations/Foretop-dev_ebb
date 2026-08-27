from keel.render.annotations import annotation, join_annotations

from ebb.finding import Finding, Severity

# GitHub workflow-command level per severity. error/warning/notice are the three levels GitHub
# Actions supports (docs.github.com/en/actions/using-workflows/workflow-commands-for-github-
# actions) — verified, not guessed, same discipline as the SARIF level mapping in render/sarif.py.
# ebb is the only product with a real severity scale to map; the other three annotate only what
# their own gate already decided is worth failing over, so they take keel's `error` default.
_ANNOTATION_LEVEL: dict[Severity, str] = {
    Severity.CRITICAL: "error",
    Severity.HIGH: "error",
    Severity.MEDIUM: "warning",
    Severity.LOW: "warning",
    Severity.INFO: "notice",
}


def render_annotations(findings: list[Finding]) -> str:
    """GitHub workflow-command syntax (`::error file=...,line=...::message`), printed to a
    step's stdout. GitHub turns these into inline PR annotations on the Files Changed tab with
    zero extra permissions and no separate API call — unlike SARIF upload, which needs
    `security-events: write`. That makes this the zero-friction default for the composite
    Action; SARIF (render/sarif.py) is still available for anyone who wants Code Scanning's
    persistent history instead.

    The escaping and line construction live in `keel.render.annotations` (Session 30) — they
    were byte-identical across four products.
    """
    lines = []
    for finding in findings:
        evidence = finding.evidence[0]
        line = evidence.locator if evidence.locator and evidence.locator.isdigit() else "1"

        message_parts = [finding.title]
        if finding.deadline:
            message_parts.append(f"Deadline: {finding.deadline.isoformat()}")
        if finding.owner:
            message_parts.append(f"Owner: {finding.owner}")

        lines.append(
            annotation(
                file=evidence.source_uri,
                line=line,
                title=f"ebb: {finding.subject} ({finding.verdict.value})",
                message="\n".join(message_parts),
                level=_ANNOTATION_LEVEL[finding.severity],
            )
        )
    return join_annotations(lines)
