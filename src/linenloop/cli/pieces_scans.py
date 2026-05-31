"""Scan and trace command groups.

Split out of :mod:`linenloop.cli.pieces` (round CA), which keeps the
piece group; pieces.register calls these registrars in the same
position as before, so group and leaf order are unchanged. The shared
scan-context argument tuple lives here because the scan import and
the piece move both take it, and pieces imports it from here rather
than the two modules defining it twice.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from linenloop import scans, traceability
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.errors import ValidationError

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg = c.required, c.integer
PERIOD = c.PERIOD_ARGS
AS_OF = (req("--as-of"),)

__all__ = ["register_scans", "register_trace"]

_CONTEXT_ARGS = ("--plant", "--customer", "--site", "--batch", "--delivery", "--at")
_IMPORT_ARGS = (
    req("--code"),
    req("--event"),
    "--tags",
    "--file",
    *_CONTEXT_ARGS,
    c.defaulted("--source", "handheld"),
)


def _tags(text: str | None) -> list[str]:
    return scans.parse_scan_text(text or "")


# --- scan handlers ----------------------------------------------------------


def _import_handler(db: Database, a: Args) -> Result:
    tags = _tags(a.tags)
    if a.file:
        try:
            tags = scans.parse_scan_text(Path(a.file).read_text(encoding="utf-8"))
        except OSError as exc:
            raise ValidationError(f"cannot read scan file {a.file}: {exc}") from exc
    result = scans.import_scans(
        db,
        c.actor_from(a),
        a.code,
        a.event,
        tags,
        scanned_at=a.at,
        source=a.source,
        plant_code=a.plant,
        customer_code=a.customer,
        site_code=a.site,
        batch_code=a.batch,
        delivery_code=a.delivery,
    )
    return result, 1 if result["anomalies"] else 0


_scan_lines = c.call_handler(scans.scan_lines, "code", "outcome")


_anomalies = c.call_handler(scans.anomaly_summary, "period_start", "period_end")


def _reconcile(db: Database, a: Args) -> Result:
    result = scans.reconcile_manifest(db, _tags(a.expected), _tags(a.scanned))
    return result, 1 if result["missing"] or result["extra"] else 0


_scans_list = c.call_handler(scans.list_scan_imports, "status", "limit")


def register_scans(groups: SubParsers) -> None:
    g = c.add_group(groups, "scan", "bulk scan imports and anomalies")
    c.register_table(
        g,
        {
            "import": (
                "import a scanner file of tags (exit 1 on anomalies)",
                _import_handler,
                _IMPORT_ARGS,
            ),
            "lines": ("stored lines of one import", _scan_lines, c.spec("=code outcome")),
            "anomalies": ("anomaly counts by source and outcome", _anomalies, PERIOD),
            "reconcile": (
                "expected versus scanned tags (exit 1 on gaps)",
                _reconcile,
                c.spec("expected! scanned!"),
            ),
        },
    )
    c.list_leaf(g, "list scan imports", _scans_list, "--status")
    c.show_leaf(g, "scan import", scans.get_scan_import)


# --- trace handlers ---------------------------------------------------------


_trace_batch = c.call_handler(traceability.batch_pieces, "batch")


_trace_forward = c.call_handler(traceability.batch_forward_trace, "batch")


_trace_co_washed = c.call_handler(traceability.co_washed_pieces, "tag")


_trace_site = c.call_handler(traceability.site_pieces_on, "customer", "site", "on")


_trace_exposure = c.call_handler(
    traceability.customer_exposure, "customer", "period_start", "period_end"
)


_trace_dwell = c.call_handler(traceability.dwell_report, "period_start", "period_end")


_trace_turnaround = c.call_handler(traceability.turnaround_report, "period_start", "period_end")


def _trace_stale(db: Database, a: Args) -> Result:
    return c.negative(traceability.stale_pieces(db, a.as_of, a.days))


def register_trace(groups: SubParsers) -> None:
    g = c.add_group(groups, "trace", "infection-control traceability")
    c.register_table(
        g,
        {
            "batch": ("pieces scanned into a wash batch", _trace_batch, c.spec("=batch")),
            "forward": (
                "where a batch's pieces were delivered next",
                _trace_forward,
                c.spec("=batch"),
            ),
            "co-washed": (
                "pieces that shared a wash with this piece",
                _trace_co_washed,
                c.spec("=tag"),
            ),
            "site": (
                "pieces present at a site on a date",
                _trace_site,
                c.spec("customer! site! on!"),
            ),
            "exposure": (
                "pieces delivered to a customer with their last batch",
                _trace_exposure,
                c.spec("customer! @period"),
            ),
            "dwell": ("customer dwell days by customer and item", _trace_dwell, PERIOD),
            "turnaround": ("collect-to-clean days by item", _trace_turnaround, PERIOD),
            "stale": (
                "active pieces not scanned recently (exit 1 when any)",
                _trace_stale,
                (*AS_OF, int_arg("--days", 30)),
            ),
        },
    )
