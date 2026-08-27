from keel.render.markdown import divider, escape_cell, row

from ebb.finding import Finding

_HEADER = ["Severity", "Verdict", "Subject", "File", "Owner", "Deadline"]


def render_markdown(findings: list[Finding]) -> str:
    """For PR comments (specs/ebb.md §2.5). The upsert-by-marker logic that avoids posting a
    second comment on every push is Session 8's job (GitHub Action wiring) — this only
    produces the content.

    Cells go through `keel.render.markdown.escape_cell` (Session 30). Before that they didn't:
    a model id from a registry, or a scanned repo's own file path, containing a literal `|`
    would silently break the row's column count. charter and lading were already escaping;
    ebb and telltale were not — found while extracting §3.2's shared table helpers.
    """
    if not findings:
        return "No model references found.\n"

    lines = [row(_HEADER), divider(len(_HEADER))]
    for finding in findings:
        evidence = finding.evidence[0]
        location = evidence.source_uri
        if evidence.locator:
            location += f":{evidence.locator}"
        lines.append(
            row(
                [
                    finding.severity.value,
                    finding.verdict.value,
                    f"`{escape_cell(finding.subject)}`",
                    escape_cell(location),
                    escape_cell(finding.owner) if finding.owner else "—",
                    finding.deadline.isoformat() if finding.deadline else "—",
                ]
            )
        )

    lines.append(f"\n**{len(findings)} finding(s)**")
    return "\n".join(lines) + "\n"
