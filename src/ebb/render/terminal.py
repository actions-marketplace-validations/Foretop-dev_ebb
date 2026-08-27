from keel.render.terminal import render_tables
from rich.table import Table

from ebb.finding import Finding


def render_terminal(findings: list[Finding], *, no_color: bool = False) -> str:
    """The Console-into-StringIO/`no_color` shell lives in `keel.render.terminal.render_tables`
    (NEXT_STEPS.md §3.2) — see its own docstring for why `no_color` matters beyond tests."""
    table = Table(title="ebb scan")
    table.add_column("Severity")
    table.add_column("Verdict")
    table.add_column("Subject")
    table.add_column("File")
    table.add_column("Line", justify="right")
    table.add_column("Owner")
    table.add_column("Deadline")

    for finding in findings:
        evidence = finding.evidence[0]
        table.add_row(
            finding.severity.value,
            finding.verdict.value,
            finding.subject,
            evidence.source_uri,
            evidence.locator or "",
            finding.owner or "—",
            finding.deadline.isoformat() if finding.deadline else "—",
        )

    return render_tables([table], f"{len(findings)} finding(s)", no_color=no_color)
