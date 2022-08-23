"""Piece, scan and trace command groups."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import TYPE_CHECKING

from linenloop import piece_life, piece_lifecycle, piece_loss, pieces, scans, traceability
from linenloop.cli import common as c
from linenloop.db import Database
from linenloop.errors import ValidationError

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req = c.required
int_arg = c.integer


def _tags(text: str | None) -> list[str]:
    return scans.parse_scan_text(text or "")


def _register_pieces(groups: SubParsers) -> None:
    group = c.add_group(groups, "piece", "individually tagged pieces")
    c.leaves(
        group,
        (
            "register",
            "commission one tagged piece",
            lambda db, a: (
                pieces.register_piece(
                    db,
                    c.actor_from(a),
                    a.tag,
                    a.item,
                    a.tag_kind,
                    a.plant,
                    a.commissioned_on,
                    a.wash_count,
                ),
                0,
            ),
            (
                req("--tag"),
                req("--item"),
                c.defaulted("--tag-kind", "barcode"),
                "--plant",
                "--commissioned-on",
                int_arg("--wash-count", 0),
            ),
        ),
        (
            "register-range",
            "commission a sequential range of tags",
            lambda db, a: (
                pieces.register_piece_range(
                    db,
                    c.actor_from(a),
                    a.item,
                    a.prefix,
                    a.first_serial,
                    a.count,
                    a.plant,
                    a.commissioned_on,
                ),
                0,
            ),
            (
                req("--item"),
                req("--prefix"),
                int_arg("--first-serial"),
                int_arg("--count"),
                "--plant",
                "--commissioned-on",
            ),
        ),
        (
            "move",
            "move one piece by a scan event",
            lambda db, a: (
                piece_lifecycle.move_piece(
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
                ),
                0,
            ),
            (
                "tag",
                req("--event"),
                "--plant",
                "--customer",
                "--site",
                "--batch",
                "--delivery",
                "--at",
                c.defaulted("--note", ""),
            ),
        ),
        (
            "history",
            "every event recorded for one piece",
            lambda db, a: (piece_lifecycle.piece_history(db, a.tag, a.limit), 0),
            ("tag", int_arg("--limit", 500)),
        ),
        (
            "counts",
            "fleet shape by item and status",
            lambda db, a: (pieces.piece_counts(db), 0),
            (),
        ),
        (
            "coverage",
            "tagged pieces versus pooled stock",
            lambda db, a: (pieces.tagged_coverage(db), 0),
            (),
        ),
        (
            "life-rule",
            "set an item's wash and age life limits",
            lambda db, a: (
                piece_life.set_life_rule(
                    db,
                    c.actor_from(a),
                    a.item,
                    a.max_washes,
                    a.max_age_days,
                    a.warn_washes,
                    a.warn_age_days,
                ),
                0,
            ),
            (
                req("--item"),
                ("--max-washes", {"type": int}),
                ("--max-age-days", {"type": int}),
                ("--warn-washes", {"type": int}),
                ("--warn-age-days", {"type": int}),
            ),
        ),
        ("life-rules", "list life rules", lambda db, a: (piece_life.list_life_rules(db), 0), ()),
        (
            "due",
            "pieces at a life limit (exit 1 when any)",
            lambda db, a: _negative(piece_life.due_for_retirement(db, a.as_of)),
            (req("--as-of"),),
        ),
        (
            "approaching",
            "pieces past a warning threshold",
            lambda db, a: (piece_life.approaching_limit(db, a.as_of), 0),
            (req("--as-of"),),
        ),
        (
            "sweep",
            "retire due pieces at the plant, flag the rest",
            lambda db, a: (piece_life.retirement_sweep(db, c.actor_from(a), a.as_of), 0),
            (req("--as-of"),),
        ),
        (
            "age-profile",
            "fleet age buckets by item",
            lambda db, a: (piece_life.age_profile(db, a.as_of), 0),
            (req("--as-of"),),
        ),
        (
            "wash-distribution",
            "pieces per wash-count bucket",
            lambda db, a: (piece_life.wash_distribution(db, a.bucket), 0),
            (int_arg("--bucket", 25),),
        ),
        (
            "forecast",
            "replacements expected within a horizon",
            lambda db, a: (piece_life.replacement_forecast(db, a.as_of, a.horizon_days), 0),
            (req("--as-of"), int_arg("--horizon-days", 90)),
        ),
        (
            "loss-candidates",
            "pieces unseen at customers (exit 1 when any)",
            lambda db, a: _negative(piece_loss.loss_candidates(db, a.as_of, a.days)),
            (req("--as-of"), int_arg("--days", 45)),
        ),
        (
            "declare-losses",
            "declare stale at-customer pieces lost",
            lambda db, a: (
                piece_loss.declare_losses(db, c.actor_from(a), a.as_of, a.days, a.customer),
                0,
            ),
            (req("--as-of"), int_arg("--days", 45), "--customer"),
        ),
        (
            "losses",
            "declared piece losses",
            lambda db, a: (piece_loss.list_losses(db, a.customer, a.status, a.limit), 0),
            ("--customer", "--status", int_arg("--limit", 500)),
        ),
        (
            "write-off",
            "write a declared loss off the fleet",
            lambda db, a: (piece_loss.write_off_loss(db, c.actor_from(a), a.tag, a.on), 0),
            ("tag", "--on"),
        ),
        (
            "recovery",
            "loss recovery rate and value at risk",
            lambda db, a: (piece_loss.recovery_report(db), 0),
            (),
        ),
        (
            "position",
            "tagged pieces with one customer",
            lambda db, a: (piece_loss.customer_piece_position(db, a.customer), 0),
            (req("--customer"),),
        ),
        (
            "attribution",
            "losses by customer, site and item",
            lambda db, a: (piece_loss.loss_attribution(db, a.period_start, a.period_end), 0),
            (req("--period-start"), req("--period-end")),
        ),
    )
    c.list_leaf(
        group,
        "list pieces",
        lambda db, a: (
            pieces.list_pieces(db, a.item, a.status, a.customer, a.plant, a.tag_kind, a.limit),
            0,
        ),
        "--item",
        "--status",
        "--customer",
        "--plant",
        "--tag-kind",
    )
    c.leaf(group, "show", "show one piece", lambda db, a: (pieces.get_piece(db, a.tag), 0), "tag")


def _negative(rows: list[object]) -> tuple[list[object], int]:
    return rows, 1 if rows else 0


def _import_handler(db: Database, a: argparse.Namespace) -> tuple[object, int]:
    tags = _tags(a.tags)
    file_path = a.file
    if file_path:
        try:
            tags = scans.parse_scan_text(Path(file_path).read_text(encoding="utf-8"))
        except OSError as exc:
            raise ValidationError(f"cannot read scan file {file_path}: {exc}") from exc
    result = scans.import_scans(
        db,
        c.actor_from(a),
        a.code,
        a.event,
        tags,
        a.plant,
        a.customer,
        a.site,
        a.batch,
        a.delivery,
        a.at,
        a.source,
    )
    return result, 1 if result["anomalies"] else 0


def _register_scans(groups: SubParsers) -> None:
    group = c.add_group(groups, "scan", "bulk scan imports and anomalies")
    c.leaves(
        group,
        (
            "import",
            "import a scanner file of tags (exit 1 on anomalies)",
            _import_handler,
            (
                req("--code"),
                req("--event"),
                "--tags",
                "--file",
                "--plant",
                "--customer",
                "--site",
                "--batch",
                "--delivery",
                "--at",
                c.defaulted("--source", "handheld"),
            ),
        ),
        (
            "lines",
            "stored lines of one import",
            lambda db, a: (scans.scan_lines(db, a.code, a.outcome), 0),
            ("code", "--outcome"),
        ),
        (
            "anomalies",
            "anomaly counts by source and outcome",
            lambda db, a: (scans.anomaly_summary(db, a.period_start, a.period_end), 0),
            (req("--period-start"), req("--period-end")),
        ),
        (
            "reconcile",
            "expected versus scanned tags (exit 1 on gaps)",
            lambda db, a: _reconcile(db, a),
            (req("--expected"), req("--scanned")),
        ),
    )
    c.list_leaf(
        group,
        "list scan imports",
        lambda db, a: (scans.list_scan_imports(db, a.status, a.limit), 0),
        "--status",
    )
    c.show_leaf(group, "scan import", scans.get_scan_import)


def _reconcile(db: Database, a: argparse.Namespace) -> tuple[object, int]:
    result = scans.reconcile_manifest(db, _tags(a.expected), _tags(a.scanned))
    gaps = bool(result["missing"] or result["extra"])
    return result, 1 if gaps else 0


def _register_trace(groups: SubParsers) -> None:
    group = c.add_group(groups, "trace", "infection-control traceability")
    c.leaves(
        group,
        (
            "batch",
            "pieces scanned into a wash batch",
            lambda db, a: (traceability.batch_pieces(db, a.batch), 0),
            ("batch",),
        ),
        (
            "forward",
            "where a batch's pieces were delivered next",
            lambda db, a: (traceability.batch_forward_trace(db, a.batch), 0),
            ("batch",),
        ),
        (
            "co-washed",
            "pieces that shared a wash with this piece",
            lambda db, a: (traceability.co_washed_pieces(db, a.tag), 0),
            ("tag",),
        ),
        (
            "site",
            "pieces present at a site on a date",
            lambda db, a: (traceability.site_pieces_on(db, a.customer, a.site, a.on), 0),
            (req("--customer"), req("--site"), req("--on")),
        ),
        (
            "exposure",
            "pieces delivered to a customer with their last batch",
            lambda db, a: (
                traceability.customer_exposure(db, a.customer, a.period_start, a.period_end),
                0,
            ),
            (req("--customer"), req("--period-start"), req("--period-end")),
        ),
        (
            "dwell",
            "customer dwell days by customer and item",
            lambda db, a: (traceability.dwell_report(db, a.period_start, a.period_end), 0),
            (req("--period-start"), req("--period-end")),
        ),
        (
            "turnaround",
            "collect-to-clean days by item",
            lambda db, a: (traceability.turnaround_report(db, a.period_start, a.period_end), 0),
            (req("--period-start"), req("--period-end")),
        ),
        (
            "stale",
            "active pieces not scanned recently (exit 1 when any)",
            lambda db, a: _negative(traceability.stale_pieces(db, a.as_of, a.days)),
            (req("--as-of"), int_arg("--days", 30)),
        ),
    )


def register(groups: SubParsers) -> None:
    _register_pieces(groups)
    _register_scans(groups)
    _register_trace(groups)
