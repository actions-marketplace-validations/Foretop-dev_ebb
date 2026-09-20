from datetime import date
from pathlib import Path

from ebb.canonicalize import canonicalize
from ebb.detect.scan_text import scan_lines
from ebb.registry.loader import Registry, load_registry
from ebb.registry.resolve import Resolved, resolve

REGISTRY_DIR = Path(__file__).resolve().parents[1] / "src" / "ebb" / "registries" / "retirements"


def _load_real_registry() -> Registry:
    return load_registry(sorted(REGISTRY_DIR.glob("*.yaml")), today=date(2026, 8, 28))


def _resolution_trace(reference: str, registry: Registry) -> list[str]:
    trace: list[str] = []
    for match in scan_lines(Path("models.py"), f'MODEL = "{reference}"'):
        normalized = canonicalize(match.matched_text)
        resolution = resolve(normalized, registry)
        if isinstance(resolution, Resolved):
            trace.append(resolution.entry.canonical_id)
        else:
            trace.append(f"unknown:{normalized}")
    return trace


def test_every_bundled_registry_entry_is_reachable_through_the_scanner() -> None:
    """Bundled retirement data is product data: every canonical id must be actionable.

    This exercises the same detector -> canonicalizer -> resolver path as a real scan. A
    registry entry that cannot reach itself through that path can never produce its sourced
    retirement verdict, regardless of how accurate the registry date is.
    """
    registry = _load_real_registry()
    unreachable = {
        entry.canonical_id: _resolution_trace(entry.canonical_id, registry)
        for entry in registry.entries
        if entry.canonical_id not in _resolution_trace(entry.canonical_id, registry)
    }

    assert not unreachable, f"unreachable registry entries: {unreachable}"


def test_every_bundled_alias_is_detectable_and_resolves_to_its_declared_entry() -> None:
    registry = _load_real_registry()
    unreachable = {
        alias: {
            "declared_entry": entry.canonical_id,
            "resolution_trace": _resolution_trace(alias, registry),
        }
        for entry in registry.entries
        for alias in entry.aliases
        if entry.canonical_id not in _resolution_trace(alias, registry)
    }

    assert not unreachable, f"unreachable registry aliases: {unreachable}"


def test_a_bedrock_inference_profile_keeps_the_bedrock_retirement_identity() -> None:
    registry = _load_real_registry()
    bedrock_id = "anthropic.claude-3-haiku-20240307-v1:0"

    assert _resolution_trace(f"us.{bedrock_id}", registry) == [bedrock_id]


# R15: reproduced live scanning the real LangChain/Langfuse repos — 84%/77% of ebb's own
# groups on those pages resolved to provider "unknown" because the registry only ever curated
# *retirement* facts. verdict.py already treats a resolved entry with no shutdown_at as CLEAR
# (SUITE_ARCHITECTURE.md §3), so this is pure data curation, not new logic: every fact below
# was fetched live against https://platform.claude.com/docs/en/about-claude/model-deprecations
# and https://platform.claude.com/docs/en/about-claude/models/overview on 2026-08-31, not
# guessed from a model's name.


def test_current_generation_anthropic_models_resolve_to_clear() -> None:
    registry = _load_real_registry()
    for reference in (
        "claude-opus-5",
        "claude-sonnet-5",
        "claude-fable-5",
        "claude-haiku-4-5",
        "claude-opus-4-8",
        "claude-opus-4-7",
        "claude-opus-4-6",
        "claude-opus-4-5",
        "claude-sonnet-4-6",
        "claude-sonnet-4-5",
    ):
        resolution = resolve(reference, registry)
        assert isinstance(resolution, Resolved), f"{reference} did not resolve at all"
        assert resolution.entry.shutdown_at is None, f"{reference} unexpectedly has a shutdown date"


def test_bare_and_latest_anthropic_aliases_resolve_to_their_real_dated_snapshot() -> None:
    """The bare/-latest forms are what real source code actually references (reproduced live
    scanning LangChain/Langfuse) — the dated snapshot alone being curated isn't enough."""
    registry = _load_real_registry()
    expected = {
        "claude-opus-4-1": "claude-opus-4-1-20250805",
        "claude-sonnet-4": "claude-sonnet-4-20250514",
        "claude-opus-4": "claude-opus-4-20250514",
        "claude-3-7-sonnet-latest": "claude-3-7-sonnet-20250219",
        "claude-3.7-sonnet-latest": "claude-3-7-sonnet-20250219",
        "claude-3-5-haiku": "claude-3-5-haiku-20241022",
        "claude-3-5-haiku-latest": "claude-3-5-haiku-20241022",
        "claude-3.5-haiku-latest": "claude-3-5-haiku-20241022",
        "claude-3-haiku": "claude-3-haiku-20240307",
        "claude-3-5-sonnet": "claude-3-5-sonnet-20241022",
        "claude-3-5-sonnet-latest": "claude-3-5-sonnet-20241022",
        "claude-3.5-sonnet-latest": "claude-3-5-sonnet-20241022",
        "claude-3-opus": "claude-3-opus-20240229",
        "claude-2": "claude-2.0",
        "claude-instant-1": "claude-instant-1.2",
        "claude-3-sonnet": "claude-3-sonnet-20240229",
    }
    for alias, canonical in expected.items():
        resolution = resolve(alias, registry)
        assert isinstance(resolution, Resolved), f"{alias} did not resolve at all"
        assert resolution.entry.canonical_id == canonical, (
            f"{alias} resolved to {resolution.entry.canonical_id!r}, expected {canonical!r}"
        )


def test_dot_separated_anthropic_version_spellings_resolve_like_their_dash_form() -> None:
    """canonicalize() deliberately does no dot/dash normalization (canonicalize.py's own
    docstring) — reproduced live scanning LangChain/Langfuse, real code references both
    spellings of the same model, so each literal spelling needs its own explicit alias."""
    registry = _load_real_registry()
    expected = {
        "claude-opus-4.1": "claude-opus-4-1-20250805",
        "claude-3.7-sonnet-20250219": "claude-3-7-sonnet-20250219",
        "claude-3.5-sonnet-20241022": "claude-3-5-sonnet-20241022",
        "claude-haiku-4.5": "claude-haiku-4-5-20251001",
        "claude-opus-4.5": "claude-opus-4-5-20251101",
        "claude-opus-4.6": "claude-opus-4-6",
        "claude-opus-4.7": "claude-opus-4-7",
        "claude-opus-4.8": "claude-opus-4-8",
        "claude-sonnet-4.5": "claude-sonnet-4-5-20250929",
        "claude-sonnet-4.6": "claude-sonnet-4-6",
    }
    for alias, canonical in expected.items():
        resolution = resolve(alias, registry)
        assert isinstance(resolution, Resolved), f"{alias} did not resolve at all"
        assert resolution.entry.canonical_id == canonical, (
            f"{alias} resolved to {resolution.entry.canonical_id!r}, expected {canonical!r}"
        )


def test_a_bedrock_only_current_generation_claude_model_resolves_to_clear() -> None:
    """anthropic.claude-sonnet-4-5-20250929-v1:0 is a full Bedrock model id (canonicalize()
    preserves the vendor prefix and -vN:M suffix for these, unlike the newer dateless
    Messages-API ids) — reproduced live scanning the real Langfuse repo."""
    registry = _load_real_registry()
    bedrock_id = "anthropic.claude-sonnet-4-5-20250929-v1:0"

    resolution = resolve(bedrock_id, registry)
    assert isinstance(resolution, Resolved), f"{bedrock_id} did not resolve at all"
    assert resolution.entry.shutdown_at is None


def test_openai_current_generation_alias_resolves_to_clear() -> None:
    """gpt-5.6 is documented as gpt-5.6-sol's own alias on
    https://developers.openai.com/api/docs/models — reproduced live scanning the real
    LangChain/Langfuse repos."""
    registry = _load_real_registry()

    resolution = resolve("gpt-5.6", registry)
    assert isinstance(resolution, Resolved)
    assert resolution.entry.canonical_id == "gpt-5.6"
    assert resolution.entry.shutdown_at is None


def test_newly_curated_openai_retirements_resolve_to_their_real_dated_snapshot() -> None:
    """Reproduced live scanning the real LangChain/Langfuse repos — every reference below
    appears in at least one of those two case studies as an unresolvable 'unknown provider'
    string. Dates and replacements transcribed live from
    https://developers.openai.com/api/docs/deprecations on 2026-08-31, not guessed from a
    model's name."""
    registry = _load_real_registry()
    for reference in (
        "gpt-3.5-turbo",
        "gpt-3.5-turbo-0301",
        "gpt-3.5-turbo-0613",
        "gpt-3.5-turbo-1106",
        "gpt-4",
        "gpt-4-0125-preview",
        "gpt-4-0314",
        "gpt-4-turbo-2024-04-09",
        "gpt-4-turbo-preview",
        "gpt-4.1-nano",
        "gpt-4.1-nano-2025-04-14",
        "gpt-5-2025-08-07",
        "gpt-5-mini-2025-08-07",
        "gpt-5-nano-2025-08-07",
        "o1",
        "o1-pro",
        "o1-pro-2025-03-19",
        "o3-2025-04-16",
        "o3-mini",
        "o3-mini-2025-01-31",
        "o3-pro-2025-06-10",
        "o4-mini",
        "o4-mini-2025-04-16",
    ):
        resolution = resolve(reference, registry)
        assert isinstance(resolution, Resolved), f"{reference} did not resolve at all"
        assert resolution.entry.shutdown_at is not None


def test_current_generation_gemini_models_resolve_to_clear() -> None:
    """Reproduced live scanning the real LangChain/Langfuse repos — confirmed live against the
    "Stable" and non-shut-down "Preview" listings at
    https://ai.google.dev/gemini-api/docs/models on 2026-08-31."""
    registry = _load_real_registry()
    for reference in (
        "gemini-2.5-flash",
        "gemini-2.5-flash-image",
        "gemini-2.5-flash-lite",
        "gemini-2.5-pro",
        "gemini-3-flash-preview",
        "gemini-3-pro-image",
        "gemini-3.1-flash-image",
        "gemini-3.1-flash-lite",
        "gemini-3.1-flash-lite-image",
        "gemini-3.1-pro-preview",
        "gemini-3.5-flash",
        "gemini-3.5-flash-lite",
        "gemini-3.6-flash",
        "gemini-3.7-flash",
        "gemini-embedding-001",
    ):
        resolution = resolve(reference, registry)
        assert isinstance(resolution, Resolved), f"{reference} did not resolve at all"
        assert resolution.entry.shutdown_at is None, f"{reference} unexpectedly has a shutdown date"


def test_gemini_1_x_dated_and_latest_aliases_resolve_to_their_retired_entry() -> None:
    """Reproduced live scanning the real LangChain/Langfuse repos — gemini-1.0-pro and
    gemini-1.5-pro are already curated as retired; these are literal alternate spellings of the
    same already-sourced fact (the -NNN GA-snapshot suffix and -latest floating-alias
    conventions are already established elsewhere in this same registry file), not new dates."""
    registry = _load_real_registry()
    expected = {
        "gemini-1.0-pro-001": "gemini-1.0-pro",
        "gemini-1.0-pro-latest": "gemini-1.0-pro",
        "gemini-1.5-pro-latest": "gemini-1.5-pro",
    }
    for alias, canonical in expected.items():
        resolution = resolve(alias, registry)
        assert isinstance(resolution, Resolved), f"{alias} did not resolve at all"
        assert resolution.entry.canonical_id == canonical
        assert resolution.entry.shutdown_at is not None


def test_ancient_anthropic_snapshots_are_curated_not_just_the_one_survivor() -> None:
    """claude-instant-1.2 was already curated; its siblings from the same real 2024-09-04
    retirement announcement were not."""
    registry = _load_real_registry()
    for reference in (
        "claude-1.0",
        "claude-1.1",
        "claude-1.2",
        "claude-1.3",
        "claude-instant-1.0",
        "claude-instant-1.1",
    ):
        resolution = resolve(reference, registry)
        assert isinstance(resolution, Resolved), f"{reference} did not resolve at all"
        assert resolution.entry.shutdown_at is not None


def test_september_registry_refresh_adds_each_reviewed_model_retirement() -> None:
    """Provider pages were reviewed on 2026-09-08; APIs, headers, and generic product names
    emitted by the extraction candidate pass are intentionally excluded from model data."""
    registry = _load_real_registry()
    expected_shutdowns = {
        "whisper-1": date(2027, 2, 26),
        "gpt-4o-transcribe": date(2027, 2, 26),
        "gpt-4o-mini-transcribe": date(2027, 2, 26),
        "gpt-4o-transcribe-diarize": date(2027, 2, 26),
        "gpt-realtime": date(2027, 1, 20),
        "gpt-audio": date(2027, 1, 20),
        "gpt-4o-audio": date(2027, 1, 20),
        "gpt-4o-realtime": date(2027, 1, 20),
        "gpt-realtime-mini": date(2027, 1, 20),
        "gpt-audio-mini": date(2027, 1, 20),
        "gpt-4o-mini-realtime": date(2027, 1, 20),
        "gpt-4o-mini-audio": date(2027, 1, 20),
        "gpt-4o-mini-transcribe-2025-03-20": date(2027, 1, 20),
        "gpt-5-pro-2025-10-06": date(2026, 12, 11),
        "gpt-image-1-mini": date(2026, 12, 1),
        "gpt-image-1.5": date(2026, 12, 1),
        "chatgpt-image-latest": date(2026, 12, 1),
        "gpt-image-1": date(2026, 10, 23),
        "ft-o4-mini-2025-04-16": date(2026, 10, 23),
        "ft-gpt-3.5-turbo": date(2026, 10, 23),
        "ft-gpt-4": date(2026, 10, 23),
        "ft-gpt-4.1-nano-2025-04-14": date(2026, 10, 23),
        "ft-babbage-002": date(2026, 10, 23),
        "ft-davinci-002": date(2026, 10, 23),
        "sora-2": date(2026, 9, 24),
        "sora-2-pro": date(2026, 9, 24),
        "sora-2-2025-10-06": date(2026, 9, 24),
        "sora-2-2025-12-08": date(2026, 9, 24),
        "sora-2-pro-2025-10-06": date(2026, 9, 24),
        "gpt-3.5-turbo-instruct": date(2026, 9, 28),
        "babbage-002": date(2026, 9, 28),
        "davinci-002": date(2026, 9, 28),
        "gemini-omni-flash-preview": date(2026, 9, 30),
        "command-r-03-2024": date(2025, 9, 15),
        "command-r-plus-04-2024": date(2025, 9, 15),
        "rerank-english-v2.0": date(2025, 4, 30),
        "rerank-multilingual-v2.0": date(2025, 4, 30),
    }
    for reference, shutdown_at in expected_shutdowns.items():
        resolution = resolve(reference, registry)
        assert isinstance(resolution, Resolved), f"{reference} did not resolve at all"
        assert resolution.entry.shutdown_at == shutdown_at


def test_september_registry_refresh_corrects_reviewed_metadata_without_rewriting_history() -> None:
    registry = _load_real_registry()
    for reference in ("claude-1.0", "claude-1.1", "claude-1.2", "claude-1.3"):
        resolution = resolve(reference, registry)
        assert isinstance(resolution, Resolved)
        assert resolution.entry.replacement_id == "claude-haiku-4-5-20251001"

    for reference in ("gemini-2.5-pro-preview-03-25", "gemini-2.5-pro-preview-05-06"):
        resolution = resolve(reference, registry)
        assert isinstance(resolution, Resolved)
        assert resolution.entry.shutdown_at == date(2025, 12, 2)
        assert resolution.entry.replacement_id == "gemini-2.5-pro"

    bedrock = resolve("ai21.jamba-1-5-large-v1:0", registry)
    assert isinstance(bedrock, Resolved)
    assert bedrock.entry.announced_at == date(2026, 5, 26)

    openai_replacements = {
        "o1-2024-12-17": "gpt-5.6-sol",
        "gpt-4-0314": "gpt-5",
        "gpt-4-0125-preview": "gpt-5",
    }
    for reference, replacement_id in openai_replacements.items():
        resolution = resolve(reference, registry)
        assert isinstance(resolution, Resolved)
        assert resolution.entry.replacement_id == replacement_id
