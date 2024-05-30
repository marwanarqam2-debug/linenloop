"""Piece, scan and trace command groups.

Handlers are named functions and registrations are tables, so each
group reads as a catalogue: verb, help, handler, arguments.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from linenloop import piece_life, piece_lifecycle, piece_loss, pieces, scans, traceability
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.errors import ValidationError

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg = c.required, c.integer
LIMIT, PERIOD = c.LIMIT_ARG, c.PERIOD_ARGS
AS_OF = (req("--as-of"),)
_CONTEXT_ARGS = ("--plant", "--customer", "--site", "--batch", "--delivery", "--at")
_MOVE_ARGS = ("tag", req("--event"), *_CONTEXT_ARGS, c.defaulted("--note", ""))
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


# --- piece handlers ---------------------------------------------------------


_register_piece = c.call_handler(
    pieces.register_piece,
    "tag",
    "item",
    "tag_kind",
    "plant",
    "commissioned_on",
    "wash_count",
    actor=True,
)


_register_range = c.call_handler(
    pieces.register_piece_range,
    "item",
    "prefix",
    "first_serial",
    "count",
    "plant",
    "commissioned_on",
    actor=True,
)


_move_piece = c.call_handler(
    piece_lifecycle.move_piece,
    "tag",
    "event",
    "plant",
    "customer",
    "site",
    "batch",
    "delivery",
    "at",
    "note",
    actor=True,
)


_piece_history = c.call_handler(piece_lifecycle.piece_history, "tag", "limit")


_piece_counts = c.call_handler(pieces.piece_counts)


_piece_coverage = c.call_handler(pieces.tagged_coverage)


_life_rule = c.call_handler(
    piece_life.set_life_rule,
    "item",
    "max_washes",
    "max_age_days",
    "warn_washes",
    "warn_age_days",
    actor=True,
)


_life_rules = c.call_handler(piece_life.list_life_rules)


def _piece_due(db: Database, a: Args) -> Result:
    return c.negative(piece_life.due_for_retirement(db, a.as_of))


_piece_approaching = c.call_handler(piece_life.approaching_limit, "as_of")


_piece_sweep = c.call_handler(piece_life.retirement_sweep, "as_of", actor=True)


_age_profile = c.call_handler(piece_life.age_profile, "as_of")


_wash_distribution = c.call_handler(piece_life.wash_distribution, "bucket")


_replacement_forecast = c.call_handler(piece_life.replacement_forecast, "as_of", "horizon_days")


def _loss_candidates(db: Database, a: Args) -> Result:
    return c.negative(piece_loss.loss_candidates(db, a.as_of, a.days))


_declare_losses = c.call_handler(piece_loss.declare_losses, "as_of", "days", "customer", actor=True)


_losses = c.call_handler(piece_loss.list_losses, "customer", "status", "limit")


_write_off = c.call_handler(piece_loss.write_off_loss, "tag", "on", actor=True)


_recovery = c.call_handler(piece_loss.recovery_report)


_position = c.call_handler(piece_loss.customer_piece_position, "customer")


_attribution = c.call_handler(piece_loss.loss_attribution, "period_start", "period_end")


_pieces_list = c.call_handler(
    pieces.list_pieces, "item", "status", "customer", "plant", "tag_kind", "limit"
)


_piece_show = c.call_handler(pieces.get_piece, "tag")


def _register_pieces(groups: SubParsers) -> None:
    g = c.add_group(groups, "piece", "individually tagged pieces")
    c.register_table(
        g,
        {
            "register": (
                "commission one tagged piece",
                _register_piece,
                (
                    req("--tag"),
                    req("--item"),
                    c.defaulted("--tag-kind", "barcode"),
                    "--plant",
                    "--commissioned-on",
                    int_arg("--wash-count", 0),
                ),
            ),
            "register-range": (
                "commission a sequential range of tags",
                _register_range,
                (
                    req("--item"),
                    req("--prefix"),
                    int_arg("--first-serial"),
                    int_arg("--count"),
                    "--plant",
                    "--commissioned-on",
                ),
            ),
            "move": ("move one piece by a scan event", _move_piece, _MOVE_ARGS),
            "history": ("every event recorded for one piece", _piece_history, ("tag", LIMIT)),
            "counts": ("fleet shape by item and status", _piece_counts, ()),
            "coverage": ("tagged pieces versus pooled stock", _piece_coverage, ()),
            "life-rule": (
                "set an item's wash and age life limits",
                _life_rule,
                (
                    req("--item"),
                    ("--max-washes", {"type": int}),
                    ("--max-age-days", {"type": int}),
                    ("--warn-washes", {"type": int}),
                    ("--warn-age-days", {"type": int}),
                ),
            ),
            "life-rules": ("list life rules", _life_rules, ()),
            "due": ("pieces at a life limit (exit 1 when any)", _piece_due, AS_OF),
            "approaching": ("pieces past a warning threshold", _piece_approaching, AS_OF),
            "sweep": ("retire due pieces at the plant, flag the rest", _piece_sweep, AS_OF),
            "age-profile": ("fleet age buckets by item", _age_profile, AS_OF),
            "wash-distribution": (
                "pieces per wash-count bucket",
                _wash_distribution,
                (int_arg("--bucket", 25),),
            ),
            "forecast": (
                "replacements expected within a horizon",
                _replacement_forecast,
                (*AS_OF, int_arg("--horizon-days", 90)),
            ),
            "loss-candidates": (
                "pieces unseen at customers (exit 1 when any)",
                _loss_candidates,
                (*AS_OF, int_arg("--days", 45)),
            ),
            "declare-losses": (
                "declare stale at-customer pieces lost",
                _declare_losses,
                (*AS_OF, int_arg("--days", 45), "--customer"),
            ),
            "losses": ("declared piece losses", _losses, ("--customer", "--status", LIMIT)),
            "write-off": ("write a declared loss off the fleet", _write_off, ("tag", "--on")),
            "recovery": ("loss recovery rate and value at risk", _recovery, ()),
            "position": ("tagged pieces with one customer", _position, (req("--customer"),)),
            "attribution": ("losses by customer, site and item", _attribution, PERIOD),
            "show": ("show one piece", _piece_show, ("tag",)),
        },
    )
    c.list_leaf(
        g, "list pieces", _pieces_list, "--item", "--status", "--customer", "--plant", "--tag-kind"
    )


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


def _register_scans(groups: SubParsers) -> None:
    g = c.add_group(groups, "scan", "bulk scan imports and anomalies")
    c.register_table(
        g,
        {
            "import": (
                "import a scanner file of tags (exit 1 on anomalies)",
                _import_handler,
                _IMPORT_ARGS,
            ),
            "lines": ("stored lines of one import", _scan_lines, ("code", "--outcome")),
            "anomalies": ("anomaly counts by source and outcome", _anomalies, PERIOD),
            "reconcile": (
                "expected versus scanned tags (exit 1 on gaps)",
                _reconcile,
                (req("--expected"), req("--scanned")),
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


def _register_trace(groups: SubParsers) -> None:
    g = c.add_group(groups, "trace", "infection-control traceability")
    c.register_table(
        g,
        {
            "batch": ("pieces scanned into a wash batch", _trace_batch, ("batch",)),
            "forward": ("where a batch's pieces were delivered next", _trace_forward, ("batch",)),
            "co-washed": ("pieces that shared a wash with this piece", _trace_co_washed, ("tag",)),
            "site": (
                "pieces present at a site on a date",
                _trace_site,
                (req("--customer"), req("--site"), req("--on")),
            ),
            "exposure": (
                "pieces delivered to a customer with their last batch",
                _trace_exposure,
                (req("--customer"), *PERIOD),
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


def register(groups: SubParsers) -> None:
    _register_pieces(groups)
    _register_scans(groups)
    _register_trace(groups)
