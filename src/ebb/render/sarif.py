from keel.render.sarif import render_sarif as _render_sarif

from ebb import __version__ as ENGINE_VERSION  # noqa: N812
from ebb.finding import Finding


def render_sarif(findings: list[Finding]) -> dict[str, object]:
    """The SARIF log envelope itself lives in `keel.render.sarif` (Session 31) — it was already
    generic, reading only `Finding`'s own shared fields, with nothing ebb-specific left except
    the driver name and engine version passed here."""
    return _render_sarif(findings, tool_name="ebb", engine_version=ENGINE_VERSION)
