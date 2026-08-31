import json
from pathlib import Path

import pytest
from keel.report import ReportError
from typer.testing import CliRunner

from ebb.cli import app

runner = CliRunner()


def make_registry_dir(tmp_path: Path) -> Path:
    registry_dir = tmp_path / "registry"
    registry_dir.mkdir()
    (registry_dir / "openai.yaml").write_text(
        """
        - canonical_id: gpt-4-turbo
          provider: openai
          shutdown_at: 2020-01-01
          source_url: https://developers.openai.com/api/docs/deprecations
          verified_at: 2026-08-12
        """
    )
    return registry_dir


def make_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text('MODEL = "gpt-4-turbo"\n')
    return repo


def test_default_table_format_exits_zero(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    registry_dir = make_registry_dir(tmp_path)

    result = runner.invoke(app, ["scan", str(repo), "--registry-dir", str(registry_dir)])

    assert result.exit_code == 0
    assert "gpt-4-turbo" in result.stdout
    assert "1 finding(s)" in result.stdout


def test_json_format_is_valid_json(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    registry_dir = make_registry_dir(tmp_path)

    result = runner.invoke(
        app, ["scan", str(repo), "--format", "json", "--registry-dir", str(registry_dir)]
    )

    assert result.exit_code == 0
    parsed = json.loads(result.stdout)
    assert len(parsed) == 1
    assert parsed[0]["subject"] == "gpt-4-turbo"
    assert parsed[0]["verdict"] == "break"


def test_annotations_format_emits_a_github_workflow_command(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    registry_dir = make_registry_dir(tmp_path)

    result = runner.invoke(
        app, ["scan", str(repo), "--format", "annotations", "--registry-dir", str(registry_dir)]
    )

    assert result.exit_code == 0
    assert "::error file=app.py,line=1,title=ebb%3A gpt-4-turbo (break)::" in result.stdout


def test_unknown_format_exits_2_not_0_or_1(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    registry_dir = make_registry_dir(tmp_path)

    result = runner.invoke(
        app, ["scan", str(repo), "--format", "bogus", "--registry-dir", str(registry_dir)]
    )

    assert result.exit_code == 2


def test_fail_on_exits_1_when_a_finding_meets_the_threshold(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    registry_dir = make_registry_dir(tmp_path)

    result = runner.invoke(
        app,
        ["scan", str(repo), "--fail-on", "critical", "--registry-dir", str(registry_dir)],
    )

    assert result.exit_code == 1


def test_fail_on_exits_0_when_no_finding_meets_the_threshold(tmp_path: Path) -> None:
    repo = tmp_path / "clean-repo"
    repo.mkdir()
    (repo / "app.py").write_text("x = 1\n")  # no model references at all
    registry_dir = make_registry_dir(tmp_path)

    result = runner.invoke(
        app,
        ["scan", str(repo), "--fail-on", "critical", "--registry-dir", str(registry_dir)],
    )

    assert result.exit_code == 0


def test_unknown_fail_on_value_exits_2(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    registry_dir = make_registry_dir(tmp_path)

    result = runner.invoke(
        app,
        ["scan", str(repo), "--fail-on", "extremely-critical", "--registry-dir", str(registry_dir)],
    )

    assert result.exit_code == 2


def test_a_registry_dir_with_no_yaml_files_still_runs_everything_resolves_unknown(
    tmp_path: Path,
) -> None:
    repo = make_repo(tmp_path)
    empty_registry_dir = tmp_path / "empty"
    empty_registry_dir.mkdir()

    result = runner.invoke(app, ["scan", str(repo), "--registry-dir", str(empty_registry_dir)])

    assert result.exit_code == 0
    assert "unknown" in result.stdout


def test_report_defaults_to_off(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = make_repo(tmp_path)
    registry_dir = make_registry_dir(tmp_path)
    calls = []
    monkeypatch.setattr("ebb.cli.maybe_report", lambda **kwargs: calls.append(kwargs))

    result = runner.invoke(app, ["scan", str(repo), "--registry-dir", str(registry_dir)])

    assert result.exit_code == 0
    assert calls == [
        {
            "enabled": False,
            "product": "ebb",
            "path": repo,
            "findings": calls[0]["findings"],
            "triage": None,
        }
    ]


def test_report_flag_calls_maybe_report_enabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path)
    registry_dir = make_registry_dir(tmp_path)
    calls = []
    monkeypatch.setattr("ebb.cli.maybe_report", lambda **kwargs: calls.append(kwargs))

    result = runner.invoke(
        app, ["scan", str(repo), "--registry-dir", str(registry_dir), "--report"]
    )

    assert result.exit_code == 0
    assert calls[0]["enabled"] is True
    assert calls[0]["product"] == "ebb"


def test_report_alone_attaches_a_real_triage_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """--report must attach TriageResult even when --format triage-json was never requested —
    the hub ingest path (Slice 3) needs it regardless of what the human-facing stdout format
    was."""
    repo = make_repo(tmp_path)
    registry_dir = make_registry_dir(tmp_path)
    calls = []
    monkeypatch.setattr("ebb.cli.maybe_report", lambda **kwargs: calls.append(kwargs))

    result = runner.invoke(
        app, ["scan", str(repo), "--registry-dir", str(registry_dir), "--report"]
    )

    assert result.exit_code == 0
    assert calls[0]["triage"] is not None
    assert calls[0]["triage"].groups


def test_report_and_triage_json_format_together_compute_triage_exactly_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The direct regression test for "share, don't double-compute": ebb's own
    classify_usage_role() re-reads and re-parses every matched source file, so computing it
    twice in one invocation would be a silent, avoidable cost regression."""
    import ebb.cli as ebb_cli

    repo = make_repo(tmp_path)
    registry_dir = make_registry_dir(tmp_path)
    calls = []
    monkeypatch.setattr("ebb.cli.maybe_report", lambda **kwargs: calls.append(kwargs))
    real_build_triage = ebb_cli.build_triage
    call_count = {"n": 0}

    def spy(*args: object, **kwargs: object) -> object:
        call_count["n"] += 1
        return real_build_triage(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr("ebb.cli.build_triage", spy)

    result = runner.invoke(
        app,
        [
            "scan",
            str(repo),
            "--registry-dir",
            str(registry_dir),
            "--format",
            "triage-json",
            "--report",
        ],
    )

    assert result.exit_code == 0
    assert call_count["n"] == 1
    assert calls[0]["triage"] is not None


def test_plain_scan_never_computes_triage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = make_repo(tmp_path)
    registry_dir = make_registry_dir(tmp_path)

    def fail_if_called(*args: object, **kwargs: object) -> object:
        raise AssertionError("build_triage should not be called for a plain --format table scan")

    monkeypatch.setattr("ebb.cli.build_triage", fail_if_called)

    result = runner.invoke(app, ["scan", str(repo), "--registry-dir", str(registry_dir)])

    assert result.exit_code == 0


def test_gate_defaults_to_off_and_makes_no_network_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path)
    registry_dir = make_registry_dir(tmp_path)

    def fail_if_called(**kwargs: object) -> object:
        raise AssertionError("maybe_fetch_gate should not be called when --gate is absent")

    monkeypatch.setattr("ebb.cli.maybe_fetch_gate", fail_if_called)

    result = runner.invoke(
        app,
        ["scan", str(repo), "--fail-on", "critical", "--registry-dir", str(registry_dir)],
    )

    assert result.exit_code == 1


def test_gate_without_fail_on_is_a_noop_and_makes_no_network_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path)
    registry_dir = make_registry_dir(tmp_path)

    def fail_if_called(**kwargs: object) -> object:
        raise AssertionError("maybe_fetch_gate should not be called without --fail-on")

    monkeypatch.setattr("ebb.cli.maybe_fetch_gate", fail_if_called)

    result = runner.invoke(app, ["scan", str(repo), "--gate", "--registry-dir", str(registry_dir)])

    assert result.exit_code == 0


def test_gate_excludes_a_baselined_finding_from_the_fail_on_decision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from keel.gate import Baseline, GateResponse

    repo = make_repo(tmp_path)
    registry_dir = make_registry_dir(tmp_path)
    # gpt-4-turbo's real identity isn't known ahead of time here — captured from a --format
    # json run of the same fixture, same style test_json_format_is_valid_json already uses.
    identity_result = runner.invoke(
        app, ["scan", str(repo), "--format", "json", "--registry-dir", str(registry_dir)]
    )
    identity = json.loads(identity_result.stdout)[0]["identity"]
    monkeypatch.setattr(
        "ebb.cli.maybe_fetch_gate",
        lambda **kwargs: GateResponse(baseline=Baseline(name="main", identities=[identity])),
    )

    result = runner.invoke(
        app,
        [
            "scan",
            str(repo),
            "--fail-on",
            "critical",
            "--gate",
            "--registry-dir",
            str(registry_dir),
        ],
    )

    assert result.exit_code == 0
    assert "gate: 1 finding(s) excluded (1 baselined)" in result.stdout


def test_gate_still_fails_when_the_baseline_does_not_cover_the_finding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from keel.gate import GateResponse

    repo = make_repo(tmp_path)
    registry_dir = make_registry_dir(tmp_path)
    monkeypatch.setattr("ebb.cli.maybe_fetch_gate", lambda **kwargs: GateResponse(baseline=None))

    result = runner.invoke(
        app,
        [
            "scan",
            str(repo),
            "--fail-on",
            "critical",
            "--gate",
            "--registry-dir",
            str(registry_dir),
        ],
    )

    assert result.exit_code == 1


def test_gate_fetch_error_exits_2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from keel.gate import GateFetchError

    repo = make_repo(tmp_path)
    registry_dir = make_registry_dir(tmp_path)

    def raise_gate_error(**kwargs: object) -> None:
        raise GateFetchError("FORETOP_TOKEN is not set")

    monkeypatch.setattr("ebb.cli.maybe_fetch_gate", raise_gate_error)

    result = runner.invoke(
        app,
        [
            "scan",
            str(repo),
            "--fail-on",
            "critical",
            "--gate",
            "--registry-dir",
            str(registry_dir),
        ],
    )

    assert result.exit_code == 2


def test_gate_and_baseline_file_together_exits_2(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    registry_dir = make_registry_dir(tmp_path)
    baseline_path = tmp_path / "baseline.yaml"
    baseline_path.write_text("name: main\nidentities: []\n")

    result = runner.invoke(
        app,
        [
            "scan",
            str(repo),
            "--fail-on",
            "critical",
            "--gate",
            "--baseline-file",
            str(baseline_path),
            "--registry-dir",
            str(registry_dir),
        ],
    )

    assert result.exit_code == 2


def test_baseline_file_excludes_a_baselined_finding_without_foretop_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("FORETOP_TOKEN", raising=False)
    repo = make_repo(tmp_path)
    registry_dir = make_registry_dir(tmp_path)
    identity_result = runner.invoke(
        app, ["scan", str(repo), "--format", "json", "--registry-dir", str(registry_dir)]
    )
    identity = json.loads(identity_result.stdout)[0]["identity"]
    baseline_path = tmp_path / "baseline.yaml"
    baseline_path.write_text(f"name: main\nidentities: [{identity}]\n")

    result = runner.invoke(
        app,
        [
            "scan",
            str(repo),
            "--fail-on",
            "critical",
            "--baseline-file",
            str(baseline_path),
            "--registry-dir",
            str(registry_dir),
        ],
    )

    assert result.exit_code == 0
    assert "gate: 1 finding(s) excluded (1 baselined)" in result.stdout


def test_suppressions_file_excludes_a_suppressed_finding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("FORETOP_TOKEN", raising=False)
    repo = make_repo(tmp_path)
    registry_dir = make_registry_dir(tmp_path)
    identity_result = runner.invoke(
        app, ["scan", str(repo), "--format", "json", "--registry-dir", str(registry_dir)]
    )
    identity = json.loads(identity_result.stdout)[0]["identity"]
    suppressions_path = tmp_path / "suppressions.yaml"
    suppressions_path.write_text(
        f"- identity: {identity}\n  owner: alice\n  reason: fp\n  expiry: 2099-01-01\n"
    )

    result = runner.invoke(
        app,
        [
            "scan",
            str(repo),
            "--fail-on",
            "critical",
            "--suppressions-file",
            str(suppressions_path),
            "--registry-dir",
            str(registry_dir),
        ],
    )

    assert result.exit_code == 0
    assert "gate: 1 finding(s) excluded (1 suppressed)" in result.stdout


def test_baseline_file_missing_path_exits_2(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    registry_dir = make_registry_dir(tmp_path)

    result = runner.invoke(
        app,
        [
            "scan",
            str(repo),
            "--fail-on",
            "critical",
            "--baseline-file",
            str(tmp_path / "does-not-exist.yaml"),
            "--registry-dir",
            str(registry_dir),
        ],
    )

    assert result.exit_code == 2


def test_report_error_exits_2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = make_repo(tmp_path)
    registry_dir = make_registry_dir(tmp_path)

    def raise_report_error(**kwargs: object) -> None:
        raise ReportError("FORETOP_TOKEN is not set")

    monkeypatch.setattr("ebb.cli.maybe_report", raise_report_error)

    result = runner.invoke(
        app, ["scan", str(repo), "--registry-dir", str(registry_dir), "--report"]
    )

    assert result.exit_code == 2
