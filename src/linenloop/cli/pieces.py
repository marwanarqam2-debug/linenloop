"""Piece, scan and trace command groups.

Handlers are named functions and registrations are tables, so each
group reads as a catalogue: verb, help, handler, arguments.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import piece_life, piece_lifecycle, piece_loss, pieces
from linenloop.cli import common as c
from linenloop.cli import pieces_scans
from linenloop.cli.common import Args, Result
from linenloop.cli.pieces_scans import _CONTEXT_ARGS
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg = c.required, c.integer
LIMIT, PERIOD = c.LIMIT_ARG, c.PERIOD_ARGS
AS_OF = (req("--as-of"),)

__all__ = ["AS_OF", "register"]

# Old private names, so register() reads as it did before the split.
_register_scans = pieces_scans.register_scans
_register_trace = pieces_scans.register_trace
_MOVE_ARGS = ("tag", req("--event"), *_CONTEXT_ARGS, c.defaulted("--note", ""))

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
                c.spec(
                    "tag! item! tag-kind:default=barcode plant commissioned-on", "wash-count:int=0"
                ),
            ),
            "register-range": (
                "commission a sequential range of tags",
                _register_range,
                c.spec("item! prefix! first-serial:int! count:int! plant commissioned-on"),
            ),
            "move": ("move one piece by a scan event", _move_piece, _MOVE_ARGS),
            "history": (
                "every event recorded for one piece",
                _piece_history,
                c.spec("=tag @limit"),
            ),
            "counts": ("fleet shape by item and status", _piece_counts, c.spec()),
            "coverage": ("tagged pieces versus pooled stock", _piece_coverage, c.spec()),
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
            "life-rules": ("list life rules", _life_rules, c.spec()),
            "due": ("pieces at a life limit (exit 1 when any)", _piece_due, AS_OF),
            "approaching": ("pieces past a warning threshold", _piece_approaching, AS_OF),
            "sweep": ("retire due pieces at the plant, flag the rest", _piece_sweep, AS_OF),
            "age-profile": ("fleet age buckets by item", _age_profile, AS_OF),
            "wash-distribution": (
                "pieces per wash-count bucket",
                _wash_distribution,
                c.spec("bucket:int=25"),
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
            "losses": ("declared piece losses", _losses, c.spec("customer status @limit")),
            "write-off": ("write a declared loss off the fleet", _write_off, c.spec("=tag on")),
            "recovery": ("loss recovery rate and value at risk", _recovery, c.spec()),
            "position": ("tagged pieces with one customer", _position, c.spec("customer!")),
            "attribution": ("losses by customer, site and item", _attribution, PERIOD),
            "show": ("show one piece", _piece_show, c.spec("=tag")),
        },
    )
    c.list_leaf(
        g, "list pieces", _pieces_list, "--item", "--status", "--customer", "--plant", "--tag-kind"
    )


def register(groups: SubParsers) -> None:
    _register_pieces(groups)
    _register_scans(groups)
    _register_trace(groups)
