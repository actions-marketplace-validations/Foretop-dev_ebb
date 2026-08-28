import re

# Normalizes infrastructure-wrapper syntax without erasing a platform-specific lifecycle.
# Vertex publisher paths collapse to the provider model id; Bedrock inference-profile routing
# prefixes collapse to the Bedrock model id, whose vendor and `-vN:M` version remain part of
# identity because AWS publishes a distinct retirement schedule. Every pattern here is verified
# against live vendor docs (CLAUDE_CODE_PLAN.md's "never write a contract from memory" applies):
#
# - AWS Bedrock cross-Region inference profile IDs are exactly "{region}.{vendor}.{model-id}",
#   e.g. `us.anthropic.claude-3-haiku-20240307-v1:0` — this literal example is drawn straight
#   from AWS's own inference-profiles-support docs, not invented.
# - Bedrock (profile or plain) model IDs carry a trailing "-v{N}:{M}" version suffix.
# - GCP Vertex AI publisher-model resource names are "publishers/{publisher}/models/{model}",
#   optionally prefixed "projects/{project}/locations/{location}/" — confirmed against Google's
#   own REST reference for the publisherModels resource.
# - Vertex AI model *versions* use a trailing "@{N}" suffix — this is GCP's general resource
#   versioning convention (used across several GCP APIs), not confirmed against a Claude-
#   specific example, so treat it as a well-hedged structural rule rather than a cited fact.
#
# Deliberately NOT handled here: stripping "-latest" / "-preview" style suffixes. Some of those
# are curated as their own whole registry entries (e.g. `chatgpt-4o-latest`, which OpenAI
# deprecated as an alias in its own right — see src/ebb/registries/retirements/openai.yaml).
# Stripping the suffix here would silently break that entry's resolution. A floating alias
# that ISN'T itself curated stays exactly as unresolvable after canonicalization as it was
# before — see resolve()'s tests (Session 4) for why that's correct, not a gap.
_BEDROCK_REGION_PREFIX = re.compile(r"^(us|eu|apac|us-gov)\.")
_BEDROCK_VENDOR = r"(?:anthropic|amazon|meta|mistral|cohere|ai21|openai|deepseek|writer|twelvelabs)"
_BEDROCK_VENDOR_PREFIX = re.compile(rf"^{_BEDROCK_VENDOR}\.")
_BEDROCK_VERSION_SUFFIX = re.compile(r"(-v\d+)?:\d+$")
_BEDROCK_MODEL_ID = re.compile(rf"^{_BEDROCK_VENDOR}\..+-v\d+:\d+$")
_VERTEX_VERSION_SUFFIX = re.compile(r"@\d+$")
_VERTEX_RESOURCE_PATH = re.compile(
    r"^(?:projects/[^/]+/locations/[^/]+/)?publishers/[^/]+/models/(?P<model_id>.+)$"
)


def canonicalize(raw_text: str) -> str:
    """Pure and isolated, per CLAUDE_CODE_PLAN.md Session 5 — no registry lookup, no I/O, no
    dependency on anything but its own input. Idempotent (canonicalize(canonicalize(x)) ==
    canonicalize(x) for all x); recognized routing wrappers converge on their platform's stable
    model identity. Both properties are verified in tests/unit/test_canonicalize_properties.py.
    """
    text = raw_text.strip()

    vertex_match = _VERTEX_RESOURCE_PATH.match(text)
    if vertex_match:
        text = vertex_match.group("model_id")

    text = _VERTEX_VERSION_SUFFIX.sub("", text)

    region_match = _BEDROCK_REGION_PREFIX.match(text)
    if region_match:
        text = text[region_match.end() :]

    # Bedrock publishes a platform-specific lifecycle and its model ids carry the platform
    # identity (`vendor.model-vN:M`). Preserve it so a Bedrock reference resolves to the AWS
    # schedule rather than silently inheriting the upstream provider's date. Cross-Region
    # inference profiles add only a routing prefix, so that prefix is removed.
    if _BEDROCK_MODEL_ID.fullmatch(text):
        return text

    text = _BEDROCK_VERSION_SUFFIX.sub("", text)

    vendor_match = _BEDROCK_VENDOR_PREFIX.match(text)
    if vendor_match:
        text = text[vendor_match.end() :]

    return text
