"""Direct unit tests for the two cases the corpus-scoring test in test_triage_role_corpus.py
deliberately excludes (notebooks: cell-relative line numbers; overrides: the fixture's expected
result depends on the thing under test being present), plus a few pure-function edge cases
worth pinning down explicitly rather than only via the corpus.
"""

from pathlib import Path

from ebb.finding import Confidence
from ebb.triage_role import UsageRole, classify_usage_role

FIXTURES_DIR = (Path(__file__).resolve().parents[1] / "usage_role_fixtures").resolve()


def test_notebooks_are_always_unknown_never_guessed() -> None:
    """detect/notebook.py's own line numbers are cell-relative, not file-relative — re-opening
    the real .ipynb and indexing into it by that line would silently grab the wrong text (or
    crash). Guessing here would be exactly the fabrication this whole redesign exists to stop,
    so notebooks are unconditionally unknown, regardless of what the match text looks like."""
    role, confidence = classify_usage_role(
        repo_root=FIXTURES_DIR / "notebook" / "01_always_unknown",
        source_uri="demo.ipynb",
        line=1,  # a real code cell, containing a real ChatOpenAI(model=...) call — irrelevant
        matched_text="gpt-4o",
    )
    assert role is UsageRole.UNKNOWN
    assert confidence is Confidence.AMBIGUOUS


def test_repo_config_override_wins_outright_over_the_heuristic() -> None:
    """Without the override, this exact file (a bare `MODEL = "gpt-4o"` module constant) would
    classify as (configuration, ambiguous) — see test_triage_role_corpus.py's
    python/06_bare_ambiguous case, which is byte-for-byte the same shape. The only difference
    here is a `.foretop/usage-roles.yaml` matching this path — proving the override changes the
    outcome, not just that it returns *something*."""
    repo_root = FIXTURES_DIR / "override" / "01_repo_config"

    role, confidence = classify_usage_role(
        repo_root=repo_root,
        source_uri="internal_tools/wrapper.py",
        line=1,
        matched_text="gpt-4o",
    )

    assert role is UsageRole.INVOCATION
    assert confidence is Confidence.CERTAIN


def test_repo_config_override_is_a_noop_when_the_path_does_not_match() -> None:
    """The same repo carries an override for internal_tools/*.py only — a file outside that
    glob must fall through to the ordinary heuristic untouched."""
    repo_root = FIXTURES_DIR / "override" / "01_repo_config"
    (repo_root / "elsewhere").mkdir(exist_ok=True)
    (repo_root / "elsewhere" / "app.py").write_text('MODEL = "gpt-4o"\n', encoding="utf-8")
    try:
        role, confidence = classify_usage_role(
            repo_root=repo_root, source_uri="elsewhere/app.py", line=1, matched_text="gpt-4o"
        )
        assert role is UsageRole.CONFIGURATION
        assert confidence is Confidence.AMBIGUOUS
    finally:
        (repo_root / "elsewhere" / "app.py").unlink()
        (repo_root / "elsewhere").rmdir()


def test_missing_override_file_falls_through_to_heuristics() -> None:
    """No .foretop/ directory at all in most fixtures — confirms absence is a real, silent
    no-op, not an error, matching every other product's optional-config convention."""
    role, confidence = classify_usage_role(
        repo_root=FIXTURES_DIR / "python" / "06_bare_ambiguous",
        source_uri="app.py",
        line=1,
        matched_text="gpt-4o",
    )
    assert role is UsageRole.CONFIGURATION
    assert confidence is Confidence.AMBIGUOUS


def test_a_path_matching_multiple_rules_uses_the_first_that_fires() -> None:
    """A file under both a test directory and a doc-shaped name — test-path is checked first
    (step 1 of the module's own documented order), so it must win over the doc-path rule, not
    the other way around and not some blend of the two."""
    role, confidence = classify_usage_role(
        repo_root=FIXTURES_DIR,
        source_uri="path_rules/tests/nested/test_client.py",
        line=2,
        matched_text="gpt-4o",
    )
    assert role is UsageRole.TEST_FIXTURE
    assert confidence is Confidence.CERTAIN


def test_out_of_range_line_number_is_unknown_not_a_crash() -> None:
    """A defensive case that should never happen in real use (line comes from the same scan
    that produced source_uri) but must degrade honestly, not raise, if it ever does."""
    role, confidence = classify_usage_role(
        repo_root=FIXTURES_DIR / "python" / "06_bare_ambiguous",
        source_uri="app.py",
        line=999,
        matched_text="gpt-4o",
    )
    assert role is UsageRole.UNKNOWN
    assert confidence is Confidence.AMBIGUOUS


def test_camel_case_and_dotted_model_keys_are_recognised(tmp_path: Path) -> None:
    """R17: `_MODEL_KEY_NAMES` matched only snake_case (`model`, `model_name`, `model_id`,
    `engine`), so `"modelName"` — the dominant convention in the entire JS/TS ecosystem — fell
    to (configuration, ambiguous), and ambiguous can never promote a group out of the review
    lane. Reproduced live: every one of Langfuse's already-retired OpenAI and Anthropic models
    sat in `review · usage context unclear` despite being pinned in a real committed config,
    including `claude-2.0`, retired 2025-07-21.

    Every key below was counted in the real langchain/langfuse trees, not invented:
    modelName (118), tokenizerModel (63), model_name (18), gen_ai.request.model (15, the OTel
    semantic convention), llm.model_name (13), provided_model_name (12)."""
    config = tmp_path / "models.json"
    for symbol in (
        "modelName",
        "tokenizerModel",
        "model_name",
        "provided_model_name",
        "llm.model_name",
        "gen_ai.request.model",
        "ANTHROPIC_MODEL",
        "deploymentName",
    ):
        config.write_text(f'{{\n  "{symbol}": "gpt-4o"\n}}\n', encoding="utf-8")
        role, confidence = classify_usage_role(
            repo_root=tmp_path, source_uri="models.json", line=2, matched_text="gpt-4o"
        )
        assert role is UsageRole.CONFIGURATION, f"{symbol} classified as {role}"
        assert confidence is Confidence.PROBABLE, f"{symbol} was only {confidence}"


def test_a_key_that_merely_contains_a_model_shaped_word_is_not_a_model_key(
    tmp_path: Path,
) -> None:
    """The counterweight to the test above, and the reason this matches whole words rather than
    a substring. Every key here was also counted in those same real trees and sits next to a
    real model id: matchPattern (126), https (111, junk lifted out of URLs), agent (66),
    name (32). Promoting these would manufacture actionable findings out of noise, which is
    worse than leaving them ambiguous."""
    config = tmp_path / "models.json"
    for symbol in ("matchPattern", "https", "agent", "name", "type", "remodel", "modelling"):
        config.write_text(f'{{\n  "{symbol}": "gpt-4o"\n}}\n', encoding="utf-8")
        _role, confidence = classify_usage_role(
            repo_root=tmp_path, source_uri="models.json", line=2, matched_text="gpt-4o"
        )
        assert confidence is Confidence.AMBIGUOUS, f"{symbol} was promoted to {confidence}"


def test_catalog_and_historical_keys_still_win_over_the_model_key_rule(
    tmp_path: Path,
) -> None:
    """`MODEL_PRICING` contains "model" but is a price table, not a live configuration — the
    historical/catalog rules run first and must keep doing so, or a pricing table would start
    reading as something to migrate."""
    config = tmp_path / "models.json"
    config.write_text('{\n  "MODEL_PRICING": "gpt-4o"\n}\n', encoding="utf-8")
    role, _ = classify_usage_role(
        repo_root=tmp_path, source_uri="models.json", line=2, matched_text="gpt-4o"
    )
    assert role is UsageRole.HISTORICAL_CATALOG

    config.write_text('{\n  "SUPPORTED_MODELS": "gpt-4o"\n}\n', encoding="utf-8")
    role, _ = classify_usage_role(
        repo_root=tmp_path, source_uri="models.json", line=2, matched_text="gpt-4o"
    )
    assert role is UsageRole.CATALOG


def test_suffix_named_test_files_are_test_fixtures(tmp_path: Path) -> None:
    """R17: `_TEST_PATH_MARKERS` covered the `test_*.py` prefix convention but not the
    `*_test.py` suffix one — even though pytest's own default `python_files` setting is
    `test_*.py *_test.py`, so ebb recognised exactly half of pytest's own default.

    Found scanning the real Significant-Gravitas/AutoGPT tree, which uses the suffix form
    throughout: `claude-opus-4-1` (retired 2026-08-05) was reported `act_now · invocation`
    on the strength of hits in anthropic_rate_card_test.py, service_unit_test.py and
    providers_test.py. A retired model exercised only by tests is inventory, and calling it
    act_now is a false actionable claim — the worst error this product can make."""
    for name in ("anthropic_rate_card_test.py", "service_unit_test.py", "client_test.ts"):
        source = tmp_path / name
        source.write_text('MODEL = "gpt-4o"\n', encoding="utf-8")
        role, confidence = classify_usage_role(
            repo_root=tmp_path, source_uri=name, line=1, matched_text="gpt-4o"
        )
        assert role is UsageRole.TEST_FIXTURE, f"{name} classified as {role}"
        assert confidence is Confidence.CERTAIN


def test_a_filename_merely_containing_test_is_not_a_test_file(tmp_path: Path) -> None:
    """The counterweight: the marker is `_test.` with both the underscore and the dot, so a
    real module whose name happens to contain the letters is not swept up."""
    for name in ("latest.py", "manifest_test_data.py", "contest.py"):
        source = tmp_path / name
        source.write_text('MODEL = "gpt-4o"\n', encoding="utf-8")
        role, _confidence = classify_usage_role(
            repo_root=tmp_path, source_uri=name, line=1, matched_text="gpt-4o"
        )
        assert role is not UsageRole.TEST_FIXTURE, f"{name} was wrongly called a test file"


# --- R30 Phase 2: historical pricing catalogs are not configuration ------------------------------


def test_the_audited_pricing_catalog_is_not_actionable(tmp_path: Path) -> None:
    """The reported defect: `default-model-prices.json` was classified `configuration`, an
    actionable role, so a retired model in a *price table* joined an Act now group.

    A pricing table records what models cost. It does not select one. The only reason it read
    as configuration is the word "default" in its filename, which the content heuristic weighted
    above what the file actually is.
    """
    target = tmp_path / "default-model-prices.json"
    target.write_text('{\n "a": 1,\n "gpt-3.5-turbo-0301": {"input": 0.0015}\n}\n')

    role, confidence = classify_usage_role(
        repo_root=tmp_path,
        source_uri="default-model-prices.json",
        line=3,
        matched_text="gpt-3.5-turbo-0301",
    )

    assert role is UsageRole.HISTORICAL_CATALOG
    assert confidence is Confidence.PROBABLE


def test_ecosystem_pricing_catalogs_are_recognised(tmp_path: Path) -> None:
    """litellm's `model_prices_and_context_window.json` is the file most likely to appear in a
    real repository and produce a page of false urgency."""
    (tmp_path / "litellm").mkdir()
    target = tmp_path / "litellm" / "model_prices_and_context_window.json"
    target.write_text('{\n "a": 1,\n "gpt-3.5-turbo-0301": {"input": 0.0015}\n}\n')

    role, _confidence = classify_usage_role(
        repo_root=tmp_path,
        source_uri="litellm/model_prices_and_context_window.json",
        line=3,
        matched_text="gpt-3.5-turbo-0301",
    )

    assert role is UsageRole.HISTORICAL_CATALOG


def test_an_unrelated_rates_file_is_not_swept_in(tmp_path: Path) -> None:
    """The over-reach this rule invites. An exchange-rate table or a rate-limit config shares a
    word with a pricing catalog and nothing else, so `model`/`llm`/`token` must also appear
    before the filename is treated as authoritative."""
    target = tmp_path / "rates.json"
    target.write_text('{\n "a": 1,\n "usd": 1.1\n}\n')

    role, _confidence = classify_usage_role(
        repo_root=tmp_path, source_uri="rates.json", line=3, matched_text="gpt-4"
    )

    assert role is not UsageRole.HISTORICAL_CATALOG


def test_a_real_model_configuration_stays_actionable(tmp_path: Path) -> None:
    """The regression that would matter most: silencing genuine configuration would hide the
    findings the product exists to report, which is worse than the false urgency being fixed."""
    (tmp_path / "config").mkdir()
    target = tmp_path / "config" / "models.json"
    target.write_text('{\n "a": 1,\n "model": "gpt-3.5-turbo-0301"\n}\n')

    role, _confidence = classify_usage_role(
        repo_root=tmp_path,
        source_uri="config/models.json",
        line=3,
        matched_text="gpt-3.5-turbo-0301",
    )

    assert role is UsageRole.CONFIGURATION


def test_a_repository_override_still_wins_over_the_filename(tmp_path: Path) -> None:
    """ "Override" means override. A repository that genuinely drives runtime selection from a
    file named like a price table must be able to say so, or the rule becomes a trap."""
    (tmp_path / ".foretop").mkdir()
    (tmp_path / ".foretop" / "usage-roles.yaml").write_text(
        "- path: default-model-prices.json\n  usage_role: invocation\n"
    )
    (tmp_path / "default-model-prices.json").write_text(
        '{\n "a": 1,\n "gpt-4": {"input": 0.03}\n}\n'
    )

    role, confidence = classify_usage_role(
        repo_root=tmp_path,
        source_uri="default-model-prices.json",
        line=3,
        matched_text="gpt-4",
    )

    assert role is UsageRole.INVOCATION
    assert confidence is Confidence.CERTAIN


def test_historical_catalogs_are_never_an_actionable_role() -> None:
    """The lane rule this classification exists to feed: `hub`/`ebb` triage must keep these out
    of Act now and Plan entirely, not merely rank them lower."""
    from ebb.triage import _ACTIONABLE_ROLES

    assert UsageRole.HISTORICAL_CATALOG not in _ACTIONABLE_ROLES
