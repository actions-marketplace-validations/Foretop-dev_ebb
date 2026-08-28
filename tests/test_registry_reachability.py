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
