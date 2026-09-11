import sys
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path

import typer
from keel.gate import (
    GateFetchError,
    GateFileError,
    NoBaselineError,
    gate_identities,
    load_local_gate,
    maybe_fetch_gate,
    select_baseline,
    summarize,
)
from keel.render.triage_json import render_triage_json
from keel.report import ReportError, maybe_report
from keel.triage import TriageResult
from rich.console import Console

from ebb.brand import BRAND
from ebb.build_findings import build_findings
from ebb.finding import Finding, Severity
from ebb.registry.loader import RegistryLoadError, load_registry
from ebb.render.annotations import render_annotations
from ebb.render.json_renderer import render_json
from ebb.render.markdown import render_markdown
from ebb.render.sarif import render_sarif
from ebb.render.terminal import render_terminal
from ebb.triage import build_triage

_FORMATS = ("table", "markdown", "json", "sarif", "annotations", "triage-json")

app = typer.Typer(
    name="ebb", help=f"{BRAND} ebb — find model identifiers before a provider retires them."
)
console = Console()
error_console = Console(stderr=True)

_SEVERITY_ORDER = [
    Severity.INFO,
    Severity.LOW,
    Severity.MEDIUM,
    Severity.HIGH,
    Severity.CRITICAL,
]


@app.callback()
def _callback() -> None:
    """Keeps `scan` addressable as `ebb scan PATH` — without a callback, Typer collapses an
    app with a single command into a bare `ebb PATH` invocation instead."""


def _default_registry_dir() -> Path:
    # Packaged as data inside the `ebb` distribution (src/ebb/registries/retirements/) so
    # `uvx foretop-ebb scan .` works on a cold machine with no monorepo checkout in sight
    # (specs/ebb.md §9's definition of done) — importlib.resources resolves relative to
    # wherever the installed package actually lives, whether that's an editable workspace
    # checkout or a normal site-packages install. --registry-dir still overrides this for
    # anyone pinning to their own fork of the data (specs/ebb.md §5: the registry becomes a
    # versioned dependency of its own eventually — this is the seam that day reuses).
    return Path(str(resources.files("ebb") / "registries" / "retirements"))


def _render(findings: list[Finding], fmt: str, *, triage: TriageResult | None = None) -> str:
    if fmt == "table":
        return render_terminal(findings, no_color=not sys.stdout.isatty())
    if fmt == "markdown":
        return render_markdown(findings)
    if fmt == "json":
        return render_json(findings)
    if fmt == "sarif":
        import json

        return json.dumps(render_sarif(findings), indent=2, sort_keys=True)
    if fmt == "annotations":
        return render_annotations(findings)
    if fmt == "triage-json":
        assert triage is not None  # guaranteed by the fmt == "triage-json" caller-side guard
        return render_triage_json(triage)
    raise ValueError(f"unknown format: {fmt!r}")


@app.command()
def scan(
    path: Path = typer.Argument(Path("."), help="Repository path to scan."),  # noqa: B008
    fmt: str = typer.Option(
        "table",
        "--format",
        help="Output format: table, markdown, json, sarif, annotations, or triage-json.",
    ),
    registry_dir: Path | None = typer.Option(  # noqa: B008
        None,
        "--registry-dir",
        help="Directory of registry YAML files. Defaults to this repo's registries/retirements/.",
    ),
    fail_on: str | None = typer.Option(
        None,
        "--fail-on",
        help="Exit 1 if any finding's severity is at or above this level "
        "(info, low, medium, high, critical). Unset: always exit 0.",
    ),
    report: bool = typer.Option(
        False,
        "--report",
        help="Send this run's findings to the hub (FORETOP_TOKEN required). Off by default. "
        "Always prints the exact payload before sending — findings are metadata only, "
        "never your source.",
    ),
    gate: bool = typer.Option(
        False,
        "--gate",
        help="Fetch the org's baseline/suppressions from the hub (FORETOP_TOKEN required) and "
        "exclude matching findings from --fail-on's decision. Off by default; a no-op unless "
        "--fail-on is also given.",
    ),
    baseline_name: str | None = typer.Option(
        None,
        "--baseline",
        help="Compare against the named hub baseline and fail if it does not exist. Without "
        "it, --gate fails on every finding that currently qualifies. Requires --gate.",
    ),
    baseline_file: Path | None = typer.Option(  # noqa: B008
        None,
        "--baseline-file",
        help="Local, no-hosted-Hub equivalent of --gate's baseline half: a hand-editable YAML "
        "file (name + identities) excluding matching findings from --fail-on's decision. "
        "Cannot be combined with --gate.",
    ),
    suppressions_file: Path | None = typer.Option(  # noqa: B008
        None,
        "--suppressions-file",
        help="Local, no-hosted-Hub equivalent of --gate's suppressions half: a hand-editable "
        "YAML list (identity/owner/reason/expiry) excluding matching findings from "
        "--fail-on's decision. Cannot be combined with --gate.",
    ),
) -> None:
    """Scan a repository for model references and report their retirement status.

    Exit codes are an API (specs/ebb.md §6): 0 clean or below --fail-on's threshold, 1 a
    finding met or exceeded --fail-on, 2 an internal error (bad --format, registry failed to
    load). These must never be conflated.
    """
    if fmt not in _FORMATS:
        error_console.print(f"Unknown --format {fmt!r}. Choose one of: {', '.join(_FORMATS)}.")
        raise typer.Exit(code=2)
    if baseline_name and not gate:
        error_console.print("--baseline requires --gate.")
        raise typer.Exit(code=2)
    if gate and (baseline_file or suppressions_file):
        error_console.print(
            "--gate cannot be combined with --baseline-file or --suppressions-file."
        )
        raise typer.Exit(code=2)

    threshold: Severity | None = None
    if fail_on is not None:
        try:
            threshold = Severity(fail_on)
        except ValueError:
            error_console.print(
                f"Unknown --fail-on {fail_on!r}. Choose one of: "
                f"{', '.join(s.value for s in _SEVERITY_ORDER)}."
            )
            raise typer.Exit(code=2) from None

    registry_paths = sorted((registry_dir or _default_registry_dir()).glob("*.yaml"))
    try:
        registry = load_registry(registry_paths)
    except RegistryLoadError as exc:
        error_console.print(f"Registry failed to load: {exc}")
        raise typer.Exit(code=2) from exc

    findings = build_findings(path.resolve(), registry)
    # Computed lazily, shared between --format triage-json and --report: build_triage is not
    # free (classify_usage_role re-reads and re-parses every matched source file), so a plain
    # scan with neither flag must never pay for it, and giving both flags at once must not pay
    # for it twice.
    triage = (
        build_triage(findings, registry=registry, repo_root=path.resolve())
        if fmt == "triage-json" or report
        else None
    )
    print(_render(findings, fmt, triage=triage))

    try:
        maybe_report(enabled=report, product="ebb", path=path, findings=findings, triage=triage)
    except ReportError as exc:
        error_console.print(str(exc))
        raise typer.Exit(code=2) from exc

    if threshold is not None:
        threshold_rank = _SEVERITY_ORDER.index(threshold)
        candidates = {
            f.identity for f in findings if _SEVERITY_ORDER.index(f.severity) >= threshold_rank
        }
        # --gate/--baseline-file/--suppressions-file are all a no-op both when unset and when
        # there's nothing --fail-on would flag anyway — no network call in either case,
        # matching --report's own offline-by-default posture (MARKETING_BRIEF.md: "runs
        # offline, no account").
        if (gate or baseline_file or suppressions_file) and candidates:
            try:
                gate_response = (
                    maybe_fetch_gate(enabled=True)
                    if gate
                    else load_local_gate(
                        baseline_path=baseline_file, suppressions_path=suppressions_file
                    )
                )
            except (GateFetchError, GateFileError) as exc:
                error_console.print(str(exc))
                raise typer.Exit(code=2) from exc
            assert gate_response is not None  # enabled=True always returns a GateResponse
            try:
                # Refuses rather than degrading to "nothing is baselined". Both are safe —
                # neither weakens the gate — but only one tells somebody their CI has been
                # comparing against a baseline that does not exist.
                selected = select_baseline(gate_response, baseline_name)
            except NoBaselineError as exc:
                error_console.print(str(exc))
                raise typer.Exit(code=2) from exc
            gate_response = gate_response.model_copy(update={"baseline": selected})
            result = gate_identities(candidates, gate_response, today=datetime.now(UTC).date())
            print(summarize(result, gate=gate_response))
            candidates -= result.excluded
        if candidates:
            raise typer.Exit(code=1)
