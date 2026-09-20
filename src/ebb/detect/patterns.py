import re

# Structural patterns, not an enumerated copy of the registry. The bundled registry has five
# deliberately supported provider surfaces: OpenAI, Anthropic, Google, Amazon Bedrock, and
# Cohere. Each expression matches a provider's documented naming shape so new snapshots in an
# existing family do not need a detector release; the registry remains the strict source of
# truth for whether a match has a verified retirement record.
#
# Word boundaries are not sufficient here: `gemini-2.0-flash-lite` used to be truncated to
# `gemini-2.0-flash` because `\b` also matches before a hyphen. These boundaries reject matches
# embedded in longer model-id-shaped tokens, preventing both truncation and partial false
# positives such as `chatgpt-4o-latest-notes`.
_START = r"(?<![A-Za-z0-9_.-])"
_END = r"(?![A-Za-z0-9_.:-])"

# OpenAI snapshots use a full ISO date, a four-digit snapshot (optionally `-preview`), or the
# standalone `-preview` suffix used by models such as `gpt-4.5-preview`.
_OPENAI_SNAPSHOT_SUFFIX = r"(?:-\d{4}-\d{2}-\d{2}|-\d{4}(?:-preview)?|-preview)"
# `4\.\d+` must precede bare `4`, or regex alternation truncates `gpt-4.1` to `gpt-4`.
_OPENAI = (
    _START
    + r"gpt-(?:4o|4\.\d+|4|3\.5|5(?:\.\d+)?)(?:-turbo(?:-instruct)?|-mini|-nano|-pro)?"
    + _OPENAI_SNAPSHOT_SUFFIX
    + r"?"
    + _END
)
_OPENAI_AUDIO = (
    _START
    + r"gpt-(?:(?:4o(?:-mini)?-(?:audio|realtime|transcribe(?:-diarize)?))|"
    + r"(?:audio|realtime)(?:-mini)?)(?:-\d{4}-\d{2}-\d{2})?"
    + _END
)
_OPENAI_IMAGE = _START + r"(?:gpt-image-1(?:-mini|\.5)?|chatgpt-image-latest)" + _END
_OPENAI_FINE_TUNED = (
    _START
    + r"ft-(?:o4-mini(?:-\d{4}-\d{2}-\d{2})?|gpt-(?:3\.5-turbo|4)|"
    + r"gpt-4\.1-nano-\d{4}-\d{2}-\d{2}|(?:babbage|davinci)-002)"
    + _END
)
_OPENAI_SORA = _START + r"sora-2(?:-pro)?(?:-\d{4}-\d{2}-\d{2})?" + _END
_OPENAI_LEGACY_COMPLETION = _START + r"(?:babbage|davinci)-002" + _END
_OPENAI_O_SERIES = (
    _START + r"o[134](?:-preview|-mini|-pro)?" + _OPENAI_SNAPSHOT_SUFFIX + r"?" + _END
)
_OPENAI_EMBEDDING = _START + r"text-embedding-(?:ada-002|3-small|3-large)" + _END
_OPENAI_OTHER = _START + r"(?:dall-e-[23]|whisper-1|chatgpt-4o-latest)" + _END

_ANTHROPIC_DATED = (
    _START
    + r"claude-\d(?:[.-]\d)?(?:-(?:opus|sonnet|haiku|instant))?(?:-\d{8})?(?:-latest)?"
    + _END
)
# Tier-before-version covers both `claude-instant-1.2` and `claude-opus-4-8` conventions.
_ANTHROPIC_NAMED = (
    _START + r"claude-(?:opus|sonnet|haiku|fable|instant)-\d+(?:[.-]\d+)?(?:-\d{8})?" + _END
)

_GOOGLE_GEMINI = (
    _START
    + r"gemini-(?:"
    + r"pro(?:-vision)?|"
    + r"omni-[a-z0-9]+(?:[.-][a-z0-9]+)*|"
    + r"(?:embedding|live|robotics)-[a-z0-9]+(?:[.-][a-z0-9]+)*|"
    + r"\d+(?:\.\d+)?-[a-z0-9]+(?:[.-][a-z0-9]+)*"
    + r")"
    + _END
)
_GOOGLE_BISON = _START + r"(?:text|chat)-bison(?:-00[12])?" + _END
_GOOGLE_MEDIA = (
    _START
    + r"(?:imagen|veo)-\d+\.\d+(?:-(?:fast|ultra))?-generate"
    + r"(?:-preview)?(?:-\d{2}-\d{2}|-\d{3})?"
    + _END
)
_GOOGLE_EMBEDDING = _START + r"text-embedding-\d{3}" + _END

# Bedrock must precede Anthropic. Otherwise the regex engine extracts only the inner Claude id
# and loses the platform identity before canonicalization can select the AWS lifecycle record.
_BEDROCK = (
    _START
    + r"(?:(?:us|eu|apac|us-gov)\.)?"
    + r"(?:ai21|amazon|anthropic|cohere|twelvelabs)\."
    + r"[a-z0-9]+(?:[.-][a-z0-9]+)*?-v\d+:\d+"
    + _END
)

_COHERE = (
    _START
    + r"(?:c4ai-aya-(?:expanse|vision)-\d+b|"
    + r"embed-(?:english(?:-light)?|multilingual)-v\d+\.\d+|"
    + r"command-r(?:-plus)?(?:-\d{2}-\d{4})?|"
    + r"rerank-(?:english|multilingual)-v\d+\.\d+)"
    + _END
)

MODEL_ID_PATTERN = re.compile(
    "|".join(
        [
            _BEDROCK,
            _OPENAI_AUDIO,
            _OPENAI_IMAGE,
            _OPENAI_FINE_TUNED,
            _OPENAI_SORA,
            _OPENAI_LEGACY_COMPLETION,
            _OPENAI,
            _OPENAI_O_SERIES,
            _OPENAI_EMBEDDING,
            _OPENAI_OTHER,
            _ANTHROPIC_DATED,
            _ANTHROPIC_NAMED,
            _GOOGLE_GEMINI,
            _GOOGLE_BISON,
            _GOOGLE_MEDIA,
            _GOOGLE_EMBEDDING,
            _COHERE,
        ]
    )
)
