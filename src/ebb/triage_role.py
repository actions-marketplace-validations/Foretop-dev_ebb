"""Classifies *how* a detected model reference is used — invoked, configured, catalogued,
documented, tested, vendored, or genuinely unknown. Pure post-processing: reads the real file
`build_findings.py` already scanned, never changes detection, canonicalization, resolution, or
`Finding` itself.

This exists because a model retiring inside a docstring example and the same model retiring
inside a live invocation are not the same problem, and treating them as equivalent is exactly
the "thousands of equivalent-looking rows" failure this whole redesign fixes. `apps/ebb/src/
ebb/triage.py` (Slice 3) uses this to decide an `IssueGroup`'s lane.

**No opaque score.** Every branch below returns a `(UsageRole, Confidence)` pair, and the
reason a caller ends up with one is always traceable to an explicit rule — a file path, a
comment marker, an AST call/assignment shape, a symbol-name family, or (highest priority) an
explicit override the repository itself declared. Nothing here is trained or tuned against
outcomes; it is read the same way `apps/ebb/src/ebb/detect/patterns.py`'s own regexes are.

**Real AST parsing exists only for Python.** No new parser dependency was added for TypeScript
(the only other executable language ebb detects, via `detect/typescript.py`) — its heuristics
fall back to `ebb.detect.scan_text.nearest_symbol`, the same same-line regex heuristic detection
itself already uses, with a lower ceiling on confidence to match. JSON/YAML/TOML are
structurally key-driven and can never be classified `invocation` — a static value cannot invoke
anything at scan time. Dockerfile/Terraform are always `configuration` — infrastructure
declares desired state, it does not invoke. Notebooks are always `unknown`: `detect/notebook.py`
already documents that cell boundaries and cell type are lost by the time a match reaches this
layer (line numbers are cell-relative, not file-relative), and guessing here would be exactly
the fabrication this whole redesign exists to stop.
"""

import ast
import fnmatch
import re
from enum import StrEnum
from pathlib import Path

import yaml

from ebb.detect.scan_text import nearest_symbol
from ebb.finding import Confidence

_OVERRIDE_CONFIG_RELATIVE_PATH = Path(".foretop") / "usage-roles.yaml"


class UsageRole(StrEnum):
    INVOCATION = "invocation"
    CONFIGURATION = "configuration"
    CATALOG = "catalog"
    HISTORICAL_CATALOG = "historical_catalog"
    DOCUMENTATION = "documentation"
    TEST_FIXTURE = "test_fixture"
    GENERATED_VENDOR = "generated_vendor"
    UNKNOWN = "unknown"


def classify_usage_role(
    *, repo_root: Path, source_uri: str, line: int, matched_text: str
) -> tuple[UsageRole, Confidence]:
    """`source_uri` is relative to `repo_root` (the same shape `Finding.evidence[0].source_uri`
    already carries); `line` is `Finding.evidence[0].locator` as an int, 1-indexed and
    file-relative for every format except notebooks (handled specially, see module docstring).
    `matched_text` is `Finding.evidence[0].excerpt` — the raw matched model string.
    """
    override = _check_override(repo_root, source_uri)
    if override is not None:
        return override, Confidence.CERTAIN

    path_result = _classify_by_path(source_uri)
    if path_result is not None:
        return path_result

    if source_uri.lower().endswith(".ipynb"):
        return UsageRole.UNKNOWN, Confidence.AMBIGUOUS

    full_path = repo_root / source_uri
    try:
        content = full_path.read_text(encoding="utf-8")
    except OSError:
        return UsageRole.UNKNOWN, Confidence.AMBIGUOUS
    lines = content.splitlines()
    if not (1 <= line <= len(lines)):
        return UsageRole.UNKNOWN, Confidence.AMBIGUOUS
    line_text = lines[line - 1]

    if _is_in_comment(line_text, matched_text):
        return UsageRole.DOCUMENTATION, Confidence.PROBABLE

    suffix = full_path.suffix.lower()
    if suffix == ".py":
        return _classify_python(content, line)
    if suffix in (".ts", ".tsx"):
        return _classify_typescript(line_text, matched_text)
    if suffix in (".json", ".yaml", ".yml", ".toml"):
        # For a *data* file the filename is stronger evidence than any key inside it. An
        # audited group put `default-model-prices.json` in a configuration group — a pricing
        # table is a historical record of what models cost, not a runtime selection, and the
        # only reason it read as configuration is the word "default" in its name. The check
        # runs before the content heuristic precisely because that heuristic is what got it
        # wrong.
        if _is_historical_catalog_file(full_path.name):
            return UsageRole.HISTORICAL_CATALOG, Confidence.PROBABLE
        return _classify_structured(line_text, matched_text)
    if full_path.name == "Dockerfile" or full_path.name.startswith("Dockerfile."):
        return UsageRole.CONFIGURATION, Confidence.PROBABLE
    if suffix == ".tf":
        return UsageRole.CONFIGURATION, Confidence.PROBABLE

    return UsageRole.UNKNOWN, Confidence.AMBIGUOUS


_HISTORICAL_CATALOG_FILE_RE = re.compile(r"(price|pricing|cost|costs|rate|rates|tariff)", re.I)
"""Filenames whose contents are a record of what models cost, not a choice of which to call.

Scoped to structured data files only (`.json`/`.yaml`/`.yml`/`.toml`) by its single caller. A
`pricing.py` module can genuinely select a model at runtime; a `prices.json` cannot — it has no
control flow. That distinction is the whole justification for treating the filename as
authoritative here and nowhere else.

PROBABLE, never CERTAIN: a repository is free to drive real behaviour from a file with any name,
and `.foretop/usage-roles.yaml` is the way to say so. Certainty here would make the override
pointless.
"""


def _is_historical_catalog_file(name: str) -> bool:
    """Whether a data file's name says it records prices rather than selects a model.

    `model` is required alongside the pricing word so that an unrelated `rates.json` — an
    exchange-rate table, a rate-limit config — is not swept in on the strength of one word.
    """
    lowered = name.lower()
    if not _HISTORICAL_CATALOG_FILE_RE.search(lowered):
        return False
    return "model" in lowered or "llm" in lowered or "token" in lowered


# ---------------------------------------------------------------- repo-config override


def _check_override(repo_root: Path, source_uri: str) -> UsageRole | None:
    """An optional `.foretop/usage-roles.yaml` at the scanned repo's root: a list of
    `{path: <glob, relative to repo root>, usage_role: <UsageRole>}` entries, first-match-wins
    in file order. An explicit match always wins outright — never blended with a heuristic's
    own confidence, since "override" means override, not "hint." Absent file → no override,
    every other product's "missing config = default behavior" convention (e.g. lading's own
    optional policy presets)."""
    config_path = repo_root / _OVERRIDE_CONFIG_RELATIVE_PATH
    if not config_path.is_file():
        return None
    try:
        entries = yaml.safe_load(config_path.read_text(encoding="utf-8")) or []
    except yaml.YAMLError:
        return None
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        pattern = entry.get("path")
        role_value = entry.get("usage_role")
        if not isinstance(pattern, str) or not isinstance(role_value, str):
            continue
        try:
            role = UsageRole(role_value)
        except ValueError:
            continue
        if fnmatch.fnmatch(source_uri, pattern):
            return role
    return None


# ---------------------------------------------------------------- path-based rules (step 1)

_TEST_PATH_MARKERS = (
    "/tests/",
    "/test/",
    "/__tests__/",
    "/test_",
    # R17: the `*_test.py` suffix convention, the other half of pytest's own default
    # `python_files = test_*.py *_test.py` — only the `test_*` prefix half was covered, so ebb
    # recognised half of pytest's default. Found scanning the real AutoGPT tree, which uses the
    # suffix form throughout: a model retired in 2026 was reported `act_now · invocation` purely
    # on hits in `*_test.py` files, a false actionable claim. Both the underscore and the
    # trailing dot are required, so `latest.py` and `manifest_test_data.py` are unaffected.
    "_test.",
    ".test.",
    ".spec.",
    ".servertest.",
    ".clienttest.",
    ".stories.",
)
"""Mostly verbatim from scripts/build-case-studies.py::_is_test_path — moved here rather than
duplicated (Slice 9 deletes the copy in that script once this lands). `.clienttest.` and
`.stories.` were added during Slice 9's real Langfuse re-scan: `.servertest.` was already
covered as that repo's own server-test convention, but its paired `.clienttest.` naming for
client-side tests was not, and Storybook `.stories.tsx` files (a standard, ecosystem-wide
convention for isolated component demos, not real invocation code) were landing as
`invocation` off a bare `model:` prop — both confirmed against the real repo's files before
being added, not guessed."""

_VENDOR_PATH_MARKERS = (
    "vendor/",
    "generated/",
    "dist/",
    "build/",
    "third_party/",
    "node_modules/",
    ".next/",
)
_DOC_PATH_PREFIXES = ("docs/", "examples/")
_DOC_PATH_NAME_PREFIXES = ("readme", "changelog")


def _is_test_path(source_uri: str) -> bool:
    lowered = source_uri.lower()
    if lowered.startswith(("tests/", "test/")):
        return True
    return any(marker in lowered for marker in _TEST_PATH_MARKERS)


def _is_vendor_path(source_uri: str) -> bool:
    lowered = source_uri.lower()
    return any(lowered.startswith(m) or f"/{m}" in lowered for m in _VENDOR_PATH_MARKERS)


def _is_doc_path(source_uri: str) -> bool:
    lowered = source_uri.lower()
    if lowered.startswith(_DOC_PATH_PREFIXES):
        return True
    if any(f"/{p}" in lowered for p in _DOC_PATH_PREFIXES):
        return True
    name = Path(source_uri).name.lower()
    return name.startswith(_DOC_PATH_NAME_PREFIXES)


def _classify_by_path(source_uri: str) -> tuple[UsageRole, Confidence] | None:
    if _is_test_path(source_uri):
        return UsageRole.TEST_FIXTURE, Confidence.CERTAIN
    if _is_vendor_path(source_uri):
        return UsageRole.GENERATED_VENDOR, Confidence.CERTAIN
    if _is_doc_path(source_uri):
        return UsageRole.DOCUMENTATION, Confidence.CERTAIN
    if ".github/workflows/" in source_uri.lower():
        return UsageRole.CONFIGURATION, Confidence.PROBABLE
    return None


# ---------------------------------------------------------------- comment check (step 2)


def _is_in_comment(line_text: str, matched_text: str) -> bool:
    """A cheap, language-agnostic unquoted-`#`/`//` scan — good enough to catch the common
    "commented-out example" case across every format ebb reads without needing a real
    tokenizer for seven different languages."""
    match_pos = line_text.find(matched_text)
    if match_pos < 0:
        return False
    in_single = in_double = False
    i = 0
    prefix = line_text[:match_pos]
    while i < len(prefix):
        ch = prefix[i]
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif not in_single and not in_double:
            if ch == "#":
                return True
            if ch == "/" and i + 1 < len(prefix) and prefix[i + 1] == "/":
                return True
        i += 1
    return False


# ---------------------------------------------------------------- symbol-name families
# Shared across Python's AST-derived symbol and TypeScript/JSON/YAML/TOML's nearest_symbol
# heuristic — the same vocabulary means the same classification regardless of which format
# happened to name it.

_CATALOG_SYMBOL_RE = re.compile(r"(_MODELS$|^SUPPORTED_|_CHOICES$|_OPTIONS$)", re.I)
_HISTORICAL_SYMBOL_RE = re.compile(r"(_PRICING$|_COST|_RATES$|LEGACY|DEPRECATED|_HISTORY$)", re.I)
_DEFAULT_SYMBOL_RE = re.compile(r"(^DEFAULT_|_DEFAULT$)", re.I)
_VALID_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_MODEL_KEY_WORDS = {"model", "engine", "deployment"}
"""Whole words that make a symbol a model-carrying key.

R17: this used to be `{"model", "model_name", "model_id", "engine"}`, compared by whole-string
equality, so it recognized snake_case and nothing else. `"modelName"` — the dominant convention
across the entire JS/TS ecosystem — missed, fell to AMBIGUOUS, and AMBIGUOUS can never promote a
group out of the review lane. Reproduced live: every already-retired OpenAI and Anthropic model
pinned in Langfuse's real committed config sat in `review · usage context unclear`, including
`claude-2.0`, retired 2025-07-21.

Matching is over word tokens rather than substrings, which is what keeps the counterweight
honest: `matchPattern`, `https`, `agent` and `name` all appear on lines carrying a real model id
in the same repositories and must keep failing, and `remodel`/`modelling` must not match a
`model` token they only contain. Counted in the real langchain/langfuse trees before choosing
the rule: modelName 118, tokenizerModel 63, model_name 18, gen_ai.request.model 15 (the OTel
semantic convention), llm.model_name 13, provided_model_name 12 — against matchPattern 126,
https 111, agent 66, name 32 on the other side."""

_SYMBOL_WORD_RE = re.compile(r"[A-Z]+(?![a-z])|[A-Z][a-z]+|[a-z]+|\d+")


def _symbol_words(symbol: str) -> set[str]:
    """Word tokens of a symbol, splitting camelCase, snake_case, dots and hyphens alike, so
    `modelName`, `provided_model_name`, `gen_ai.request.model` and `ANTHROPIC_MODEL` all yield a
    `model` token while `matchPattern` and `modelling` do not."""
    return {word.lower() for word in _SYMBOL_WORD_RE.findall(symbol)}


def _classify_by_symbol_family(
    symbol: str, *, bare_model_role: UsageRole, fallback: tuple[UsageRole, Confidence]
) -> tuple[UsageRole, Confidence]:
    # Catalog and historical run first and must keep doing so: `MODEL_PRICING` carries a `model`
    # token but is a price table, not a live configuration, and reading it as something to
    # migrate would be a false actionable finding.
    if _CATALOG_SYMBOL_RE.search(symbol):
        return UsageRole.CATALOG, Confidence.PROBABLE
    if _HISTORICAL_SYMBOL_RE.search(symbol):
        return UsageRole.HISTORICAL_CATALOG, Confidence.PROBABLE
    if _DEFAULT_SYMBOL_RE.search(symbol):
        return UsageRole.CONFIGURATION, Confidence.PROBABLE
    if _symbol_words(symbol) & _MODEL_KEY_WORDS:
        return bare_model_role, Confidence.PROBABLE
    return fallback


# ---------------------------------------------------------------- TypeScript (step 4)

_TS_TEST_CALL_RE = re.compile(r"\b(describe|it|test)\s*\(", re.I)


def _classify_typescript(line_text: str, matched_text: str) -> tuple[UsageRole, Confidence]:
    if _TS_TEST_CALL_RE.search(line_text):
        return UsageRole.TEST_FIXTURE, Confidence.PROBABLE
    match_start = line_text.find(matched_text)
    symbol = nearest_symbol(line_text, max(match_start, 0))
    # A bare "model" key on its own line reads as an SDK call argument (invocation) far more
    # often than a static catalog entry in real TypeScript — real catalogs are far more
    # commonly arrays of bare strings than objects keyed "model", so this is the disclosed,
    # bounded trade-off: PROBABLE, never CERTAIN, for exactly this reason.
    return _classify_by_symbol_family(
        symbol,
        bare_model_role=UsageRole.INVOCATION,
        fallback=(UsageRole.UNKNOWN, Confidence.AMBIGUOUS),
    )


# ---------------------------------------------------------------- JSON/YAML/TOML (step 5)


def _classify_structured(line_text: str, matched_text: str) -> tuple[UsageRole, Confidence]:
    match_start = line_text.find(matched_text)
    symbol = nearest_symbol(line_text, max(match_start, 0))
    # A static value can never invoke anything at scan time, so a bare "model" key here reads
    # as configuration, not invocation — the opposite default from TypeScript, deliberately.
    return _classify_by_symbol_family(
        symbol,
        bare_model_role=UsageRole.CONFIGURATION,
        fallback=(UsageRole.CONFIGURATION, Confidence.AMBIGUOUS),
    )


# ---------------------------------------------------------------- Python (step 3, real AST)

_INVOCATION_CALL_NAMES = {
    "chatopenai",
    "chatanthropic",
    "azurechatopenai",
    "chatvertexai",
    "chatbedrock",
    "openai",
    "anthropic",
    "invoke",
    "predict",
    "generate",
    "chat",
    "create",
}


def _is_in_docstring(tree: ast.Module, line: int) -> bool:
    """The exact algorithm proven in scripts/build-case-studies.py::_is_in_docstring, moved
    here rather than duplicated (Slice 9 deletes the copy)."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.Module | ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            continue
        if not (node.body and isinstance(node.body[0], ast.Expr)):
            continue
        first = node.body[0]
        if not isinstance(first.value, ast.Constant) or not isinstance(first.value.value, str):
            continue
        if first.lineno <= line <= (first.end_lineno or first.lineno):
            return True
    return False


def _call_name(func: ast.expr) -> str | None:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _call_suggests_invocation(call: ast.Call) -> bool:
    for kw in call.keywords:
        # Same word-token rule the symbol families use (R17) — a Python SDK keyword is
        # `model=`/`model_name=` far more often than camelCase, but `deployment_name=`
        # (Azure OpenAI's own argument) was missed by the old exact-name set.
        if kw.arg and _symbol_words(kw.arg) & _MODEL_KEY_WORDS:
            return True
    name = _call_name(call.func)
    return name is not None and name.lower() in _INVOCATION_CALL_NAMES


def _innermost_by_span(
    tree: ast.Module, line: int, node_types: tuple[type[ast.AST], ...]
) -> ast.AST | None:
    """The smallest-span node of the given type(s) whose lineno..end_lineno contains `line` —
    "innermost" for nested containers (a catalog dict nested inside a module, a call nested
    inside a function), not just the first match a walk happens to find."""
    best: ast.AST | None = None
    best_span = None
    for node in ast.walk(tree):
        if not isinstance(node, node_types):
            continue
        start = getattr(node, "lineno", None)
        end = getattr(node, "end_lineno", start)
        if start is None or end is None or not (start <= line <= end):
            continue
        span = end - start
        if best_span is None or span < best_span:
            best, best_span = node, span
    return best


def _innermost_function_default(tree: ast.Module, line: int) -> bool:
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        for default in (*node.args.defaults, *node.args.kw_defaults):
            if default is None:
                continue
            start, end = default.lineno, default.end_lineno or default.lineno
            if start <= line <= end:
                return True
    return False


def _assign_target_name(node: ast.Assign | ast.AnnAssign) -> str | None:
    target = node.targets[0] if isinstance(node, ast.Assign) else node.target
    if isinstance(target, ast.Name):
        return target.id
    if isinstance(target, ast.Attribute):
        return target.attr
    return None


def _classify_python(content: str, line: int) -> tuple[UsageRole, Confidence]:
    try:
        tree = ast.parse(content)
    except (SyntaxError, ValueError):
        return UsageRole.UNKNOWN, Confidence.AMBIGUOUS

    if _is_in_docstring(tree, line):
        return UsageRole.DOCUMENTATION, Confidence.CERTAIN

    call = _innermost_by_span(tree, line, (ast.Call,))
    if isinstance(call, ast.Call) and _call_suggests_invocation(call):
        return UsageRole.INVOCATION, Confidence.PROBABLE

    if _innermost_function_default(tree, line):
        return UsageRole.CONFIGURATION, Confidence.PROBABLE

    assign = _innermost_by_span(tree, line, (ast.Assign, ast.AnnAssign))
    if isinstance(assign, ast.Assign | ast.AnnAssign):
        symbol = _assign_target_name(assign)
        if symbol is not None:
            if _CATALOG_SYMBOL_RE.search(symbol):
                return UsageRole.CATALOG, Confidence.PROBABLE
            if _HISTORICAL_SYMBOL_RE.search(symbol):
                return UsageRole.HISTORICAL_CATALOG, Confidence.PROBABLE
            if _DEFAULT_SYMBOL_RE.search(symbol):
                return UsageRole.CONFIGURATION, Confidence.PROBABLE
            if _VALID_IDENTIFIER_RE.match(symbol):
                return UsageRole.CONFIGURATION, Confidence.AMBIGUOUS

    return UsageRole.UNKNOWN, Confidence.AMBIGUOUS
