"""Piece, scan and trace command groups.

Handlers are named functions and registrations are tables, so each
group reads as a catalogue: verb, help, handler, arguments.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from linenloop import piece_life, piece_lifecycle, piece_loss, pieces, scans, traceability
from linenloop.cli import common as c
from linenloop.db import Database
from linenloop.errors import ValidationError

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req = c.required
int_arg = c.integer
Args = argparse.Namespace
Result = tuple[Any, int]
LIMIT = int_arg("--limit", 500)
PERIOD = (req("--period-start"), req("--period-end"))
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


def _negative(rows: Sequence[object]) -> tuple[Sequence[object], int]:
    return rows, 1 if rows else 0


def _tags(text: str | None) -> list[str]:
    return scans.parse_scan_text(text or "")


# --- piece handlers ---------------------------------------------------------


def _register_piece(db: Database, a: Args) -> Result:
    return pieces.register_piece(
        db, c.actor_from(a), a.tag, a.item, a.tag_kind, a.plant, a.commissioned_on, a.wash_count
    ), 0


def _register_range(db: Database, a: Args) -> Result:
    return pieces.register_piece_range(
        db, c.actor_from(a), a.item, a.prefix, a.first_serial, a.count, a.plant, a.commissioned_on
    ), 0


def _move_piece(db: Database, a: Args) -> Result:
    return piece_lifecycle.move_piece(
        db,
        c.actor_from(a),
        a.tag,
        a.event,
        a.plant,
        a.customer,
        a.site,
        a.batch,
        a.delivery,
        a.at,
        a.note,
    ), 0


def _piece_history(db: Database, a: Args) -> Result:
    return piece_lifecycle.piece_history(db, a.tag, a.limit), 0


def _piece_counts(db: Database, a: Args) -> Result:
    return pieces.piece_counts(db), 0


def _piece_coverage(db: Database, a: Args) -> Result:
    return pieces.tagged_coverage(db), 0


def _life_rule(db: Database, a: Args) -> Result:
    return piece_life.set_life_rule(
        db, c.actor_from(a), a.item, a.max_washes, a.max_age_days, a.warn_washes, a.warn_age_days
    ), 0


def _life_rules(db: Database, a: Args) -> Result:
    return piece_life.list_life_rules(db), 0


def _piece_due(db: Database, a: Args) -> Result:
    return _negative(piece_life.due_for_retirement(db, a.as_of))


def _piece_approaching(db: Database, a: Args) -> Result:
    return piece_life.approaching_limit(db, a.as_of), 0


def _piece_sweep(db: Database, a: Args) -> Result:
    return piece_life.retirement_sweep(db, c.actor_from(a), a.as_of), 0


def _age_profile(db: Database, a: Args) -> Result:
    return piece_life.age_profile(db, a.as_of), 0


def _wash_distribution(db: Database, a: Args) -> Result:
    return piece_life.wash_distribution(db, a.bucket), 0


def _replacement_forecast(db: Database, a: Args) -> Result:
    return piece_life.replacement_forecast(db, a.as_of, a.horizon_days), 0


def _loss_candidates(db: Database, a: Args) -> Result:
    return _negative(piece_loss.loss_candidates(db, a.as_of, a.days))


def _declare_losses(db: Database, a: Args) -> Result:
    return piece_loss.declare_losses(db, c.actor_from(a), a.as_of, a.days, a.customer), 0


def _losses(db: Database, a: Args) -> Result:
    return piece_loss.list_losses(db, a.customer, a.status, a.limit), 0


def _write_off(db: Database, a: Args) -> Result:
    return piece_loss.write_off_loss(db, c.actor_from(a), a.tag, a.on), 0


def _recovery(db: Database, a: Args) -> Result:
    return piece_loss.recovery_report(db), 0


def _position(db: Database, a: Args) -> Result:
    return piece_loss.customer_piece_position(db, a.customer), 0


def _attribution(db: Database, a: Args) -> Result:
    return piece_loss.loss_attribution(db, a.period_start, a.period_end), 0


def _pieces_list(db: Database, a: Args) -> Result:
    return pieces.list_pieces(db, a.item, a.status, a.customer, a.plant, a.tag_kind, a.limit), 0


def _piece_show(db: Database, a: Args) -> Result:
    return pieces.get_piece(db, a.tag), 0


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


def _scan_lines(db: Database, a: Args) -> Result:
    return scans.scan_lines(db, a.code, a.outcome), 0


def _anomalies(db: Database, a: Args) -> Result:
    return scans.anomaly_summary(db, a.period_start, a.period_end), 0


def _reconcile(db: Database, a: Args) -> Result:
    result = scans.reconcile_manifest(db, _tags(a.expected), _tags(a.scanned))
    return result, 1 if result["missing"] or result["extra"] else 0


def _scans_list(db: Database, a: Args) -> Result:
    return scans.list_scan_imports(db, a.status, a.limit), 0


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


def _trace_batch(db: Database, a: Args) -> Result:
    return traceability.batch_pieces(db, a.batch), 0


def _trace_forward(db: Database, a: Args) -> Result:
    return traceability.batch_forward_trace(db, a.batch), 0


def _trace_co_washed(db: Database, a: Args) -> Result:
    return traceability.co_washed_pieces(db, a.tag), 0


def _trace_site(db: Database, a: Args) -> Result:
    return traceability.site_pieces_on(db, a.customer, a.site, a.on), 0


def _trace_exposure(db: Database, a: Args) -> Result:
    return traceability.customer_exposure(db, a.customer, a.period_start, a.period_end), 0


def _trace_dwell(db: Database, a: Args) -> Result:
    return traceability.dwell_report(db, a.period_start, a.period_end), 0


def _trace_turnaround(db: Database, a: Args) -> Result:
    return traceability.turnaround_report(db, a.period_start, a.period_end), 0


def _trace_stale(db: Database, a: Args) -> Result:
    return _negative(traceability.stale_pieces(db, a.as_of, a.days))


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
