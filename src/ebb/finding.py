"""Re-export shim: the Finding schema moved to keel.finding in Session 26.

SUITE_ARCHITECTURE.md §3 always called this "the keystone: everything flows from this" and
listed all five products in ProductCode — but the module lived here, in ebb, and four of five
products never emitted a Finding at all. Session 26 moved it to packages/keel so the other
four can adopt it one at a time (telltale first), because every paid tier on the pricing page
is a query across products and that needs one shape in one table.

This shim keeps `from ebb.finding import ...` working unchanged for ebb's own eight importing
modules — same approach apps/telltale/src/telltale/walk.py (Session 10) and
apps/undertow-crawler/src/undertow_crawler/fetch.py (Session 20) already use for their own
extractions. ebb's behaviour did not change; its full test suite passing untouched is the
proof.
"""

from keel.finding import (
    Confidence,
    Evidence,
    Finding,
    FindingState,
    ProductCode,
    Severity,
    Verdict,
)

__all__ = [
    "Confidence",
    "Evidence",
    "Finding",
    "FindingState",
    "ProductCode",
    "Severity",
    "Verdict",
]
