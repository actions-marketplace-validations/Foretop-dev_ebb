from datetime import UTC, date, datetime
from pathlib import Path

from keel.finding import Confidence, Evidence, Finding, FindingState, ProductCode, Severity, Verdict
from keel.triage import Lane

from ebb.registry.loader import Registry
from ebb.registry.models import Provider, RegistryEntry
from ebb.triage import build_triage


def make_registry(**overrides: object) -> Registry:
    defaults: dict[str, object] = {
        "canonical_id": "gpt-4-turbo-2024-04-09",
        "provider": Provider.OPENAI,
        "aliases": [],
        "announced_at": None,
        "shutdown_at": date(2026, 4, 20),
        "replacement_id": "gpt-5.6-sol",
        "source_url": "https://example.com/deprecations",
        "verified_at": date(2026, 8, 12),
    }
    defaults.update(overrides)
    entry = RegistryEntry(**defaults)  # type: ignore[arg-type]
    return Registry(entries=(entry,), version="testversion")


def make_finding(**overrides: object) -> Finding:
    evidence_list = overrides.pop("evidence", None) or [
        Evidence(
            source_uri="app.py",
            locator="1",
            excerpt="gpt-4-turbo-2024-04-09",
            retrieved_at=datetime(2026, 8, 12, tzinfo=UTC),
            content_hash="abc123",
        )
    ]
    defaults: dict[str, object] = {
        "identity": "deadbeef",
        "product": ProductCode.EBB,
        "rule_id": "ebb.retirement",
        "subject": "gpt-4-turbo-2024-04-09",
        "severity": Severity.HIGH,
        "confidence": Confidence.CERTAIN,
        "title": "gpt-4-turbo-2024-04-09 retired 2026-04-20",
        "detail_md": "details",
        "evidence": evidence_list,
        "owner": None,
        "deadline": date(2026, 4, 20),
        "verdict": Verdict.BREAK,
        "state": FindingState.NEW,
        "first_seen_run": "run-1",
        "rule_version": "registryversion123",
        "engine_version": "0.1.0",
    }
    defaults.update(overrides)
    return Finding(**defaults)  # type: ignore[arg-type]


def write(repo_root: Path, relative: str, content: str) -> None:
    path = repo_root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def evidence_for(source_uri: str, line: int, matched_text: str) -> Evidence:
    return Evidence(
        source_uri=source_uri,
        locator=str(line),
        excerpt=matched_text,
        retrieved_at=datetime(2026, 8, 12, tzinfo=UTC),
        content_hash="abc123",
    )


def test_break_verdict_with_an_invocation_occurrence_is_act_now(tmp_path: Path) -> None:
    write(tmp_path, "app.py", 'llm = ChatOpenAI(model="gpt-4-turbo-2024-04-09")\n')
    finding = make_finding(evidence=[evidence_for("app.py", 1, "gpt-4-turbo-2024-04-09")])

    result = build_triage([finding], registry=make_registry(), repo_root=tmp_path)

    assert len(result.groups) == 1
    group = result.groups[0]
    assert group.lane is Lane.ACT_NOW
    assert "invocation" in group.reason
    assert group.occurrence_count == 1
    assert group.attributes["provider"] == "openai"
    assert group.attributes["replacement_id"] == "gpt-5.6-sol"
    assert group.attributes["usage_role_confidence"] == "probable"


def test_act_now_and_plan_groups_always_carry_a_usage_role_confidence_attribute(
    tmp_path: Path,
) -> None:
    """A downstream consumer (scripts/build-case-studies.py's "don't claim an actionable Ebb
    count until usage-role confidence is probable-or-better" guard) reads this attribute
    directly rather than re-deriving classification — it must be present on every act_now/plan
    group and absent on every review/inventory group, since only act_now/plan requires a
    confident actionable occurrence in the first place."""
    write(tmp_path, "app.py", 'llm = ChatOpenAI(model="gpt-4-turbo-2024-04-09")\n')
    write(tmp_path, "docs/example.md", "gpt-4-turbo-2024-04-09")
    findings = [
        make_finding(evidence=[evidence_for("app.py", 1, "gpt-4-turbo-2024-04-09")]),
        make_finding(
            identity="id-doc",
            verdict=Verdict.UNKNOWN,
            subject="unregistered-model",
            deadline=None,
            evidence=[evidence_for("docs/example.md", 1, "unregistered-model")],
        ),
    ]

    result = build_triage(findings, registry=make_registry(), repo_root=tmp_path)

    by_lane = {g.lane: g for g in result.groups}
    assert by_lane[Lane.ACT_NOW].attributes["usage_role_confidence"] in ("probable", "certain")
    assert "usage_role_confidence" not in by_lane[Lane.REVIEW].attributes


def test_drift_verdict_with_a_configuration_occurrence_is_plan(tmp_path: Path) -> None:
    write(tmp_path, "app.py", 'DEFAULT_MODEL = "gpt-4-turbo-2024-04-09"\n')
    finding = make_finding(
        verdict=Verdict.DRIFT,
        deadline=date(2027, 1, 1),
        evidence=[evidence_for("app.py", 1, "gpt-4-turbo-2024-04-09")],
    )

    result = build_triage(
        [finding],
        registry=make_registry(shutdown_at=date(2027, 1, 1)),
        repo_root=tmp_path,
    )

    assert result.groups[0].lane is Lane.PLAN
    assert "configuration" in result.groups[0].reason


def test_break_verdict_inside_a_docstring_is_inventory_not_act_now(tmp_path: Path) -> None:
    """The exact LangChain shape this whole redesign targets: a retired model quoted in a
    usage example must not read as an active problem."""
    write(
        tmp_path,
        "app.py",
        'def f():\n    """\n    >>> ChatOpenAI(model="gpt-4-turbo-2024-04-09")\n    """\n',
    )
    finding = make_finding(evidence=[evidence_for("app.py", 3, "gpt-4-turbo-2024-04-09")])

    result = build_triage([finding], registry=make_registry(), repo_root=tmp_path)

    group = result.groups[0]
    assert group.lane is Lane.INVENTORY
    assert "documentation" in group.reason


def test_unknown_verdict_is_always_review_regardless_of_usage_role(tmp_path: Path) -> None:
    write(tmp_path, "app.py", 'llm = ChatOpenAI(model="totally-unregistered-model")\n')
    finding = make_finding(
        subject="totally-unregistered-model",
        verdict=Verdict.UNKNOWN,
        deadline=None,
        confidence=Confidence.PROBABLE,
        evidence=[evidence_for("app.py", 1, "totally-unregistered-model")],
    )

    result = build_triage([finding], registry=make_registry(), repo_root=tmp_path)

    group = result.groups[0]
    assert group.lane is Lane.REVIEW
    assert group.attributes["provider"] == "unknown"


def test_clear_verdict_is_inventory(tmp_path: Path) -> None:
    write(tmp_path, "app.py", 'llm = ChatOpenAI(model="gpt-4-turbo-2024-04-09")\n')
    finding = make_finding(
        verdict=Verdict.CLEAR,
        deadline=None,
        evidence=[evidence_for("app.py", 1, "gpt-4-turbo-2024-04-09")],
    )

    result = build_triage([finding], registry=make_registry(shutdown_at=None), repo_root=tmp_path)

    assert result.groups[0].lane is Lane.INVENTORY


def test_ambiguous_bare_configuration_on_a_break_verdict_floors_to_review(tmp_path: Path) -> None:
    """A bare module-level `MODEL = "..."` (ebb.triage_role's AMBIGUOUS-confidence case) is
    real config, but not confidently enough classified to call it act_now off a guess — nor is
    it inventory-shaped (docs/tests/vendor/historical). It must land in review, not either
    extreme."""
    write(tmp_path, "app.py", 'MODEL = "gpt-4-turbo-2024-04-09"\n')
    finding = make_finding(evidence=[evidence_for("app.py", 1, "gpt-4-turbo-2024-04-09")])

    result = build_triage([finding], registry=make_registry(), repo_root=tmp_path)

    group = result.groups[0]
    assert group.lane is Lane.REVIEW
    assert "usage context unclear" in group.reason


def test_two_occurrences_of_the_same_model_collapse_into_one_group(tmp_path: Path) -> None:
    write(tmp_path, "a.py", 'llm = ChatOpenAI(model="gpt-4-turbo-2024-04-09")\n')
    write(tmp_path, "b.py", 'llm2 = ChatOpenAI(model="gpt-4-turbo-2024-04-09")\n')
    findings = [
        make_finding(identity="id-a", evidence=[evidence_for("a.py", 1, "gpt-4-turbo-2024-04-09")]),
        make_finding(identity="id-b", evidence=[evidence_for("b.py", 1, "gpt-4-turbo-2024-04-09")]),
    ]

    result = build_triage(findings, registry=make_registry(), repo_root=tmp_path)

    assert len(result.groups) == 1
    assert result.groups[0].occurrence_count == 2
    assert {occ.finding_identity for occ in result.groups[0].occurrences} == {"id-a", "id-b"}


def test_an_invocation_and_a_test_occurrence_of_the_same_model_still_act_now(
    tmp_path: Path,
) -> None:
    """The real-code occurrence must not be diluted by a test occurrence of the same model —
    the group is act_now because at least one occurrence is a confident, active use, and
    context_count reports both contexts existed."""
    write(tmp_path, "app.py", 'llm = ChatOpenAI(model="gpt-4-turbo-2024-04-09")\n')
    write(tmp_path, "tests/test_app.py", 'model = "gpt-4-turbo-2024-04-09"\n')
    findings = [
        make_finding(
            identity="id-real", evidence=[evidence_for("app.py", 1, "gpt-4-turbo-2024-04-09")]
        ),
        make_finding(
            identity="id-test",
            evidence=[evidence_for("tests/test_app.py", 1, "gpt-4-turbo-2024-04-09")],
        ),
    ]

    result = build_triage(findings, registry=make_registry(), repo_root=tmp_path)

    group = result.groups[0]
    assert group.lane is Lane.ACT_NOW
    assert group.occurrence_count == 2
    assert group.context_count == 2


def test_different_models_produce_different_groups(tmp_path: Path) -> None:
    write(tmp_path, "app.py", 'a = "gpt-4-turbo-2024-04-09"\nb = "claude-3-haiku-20240307"\n')
    findings = [
        make_finding(
            identity="id-a", evidence=[evidence_for("app.py", 1, "gpt-4-turbo-2024-04-09")]
        ),
        make_finding(
            identity="id-b",
            subject="claude-3-haiku-20240307",
            evidence=[evidence_for("app.py", 2, "claude-3-haiku-20240307")],
        ),
    ]

    result = build_triage(findings, registry=make_registry(), repo_root=tmp_path)

    assert len(result.groups) == 2
    assert {g.label for g in result.groups} == {"gpt-4-turbo-2024-04-09", "claude-3-haiku-20240307"}


def test_observations_counts_every_raw_finding_not_just_groups(tmp_path: Path) -> None:
    write(tmp_path, "a.py", 'llm = ChatOpenAI(model="gpt-4-turbo-2024-04-09")\n')
    write(tmp_path, "b.py", 'llm2 = ChatOpenAI(model="gpt-4-turbo-2024-04-09")\n')
    findings = [
        make_finding(identity="id-a", evidence=[evidence_for("a.py", 1, "gpt-4-turbo-2024-04-09")]),
        make_finding(identity="id-b", evidence=[evidence_for("b.py", 1, "gpt-4-turbo-2024-04-09")]),
    ]

    result = build_triage(findings, registry=make_registry(), repo_root=tmp_path)

    assert result.observations == 2
    assert result.issue_groups == 1
