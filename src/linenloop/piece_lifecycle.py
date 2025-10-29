"""Piece lifecycle: applying classified scan events to one piece.

Classification (event table, context resolution, anomaly checks)
lives in :mod:`linenloop.piece_scan`; this module owns the write
side -- the state move, its ledger row and loss side effects.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.piece_scan import (
    EVENT_KINDS,
    EVENTS,
    RETIREMENT_REASONS,
    ScanContext,
    _location_label,
    classify_event,
    resolve_context,
)
from linenloop.pieces import get_piece

__all__ = [
    "EVENTS",
    "EVENT_KINDS",
    "RETIREMENT_REASONS",
    "ScanContext",
    "apply_event",
    "classify_event",
    "move_piece",
    "piece_history",
    "resolve_context",
]


def apply_event(
    db: Database,
    actor: str,
    piece: Row,
    event_kind: str,
    context: ScanContext,
    scanned_at: str,
    note: str = "",
    source: str = "manual",
) -> Row:
    """Write one accepted event and move the piece. Caller checked rules."""
    _allowed, target = EVENTS[event_kind]
    status = str(piece["status"])
    plant_id = context.plant_id or context.batch_plant_id or piece["plant_id"]
    customer_id = context.customer_id if target == "at_customer" else None
    if event_kind in ("collect", "mark_lost", "retire") and status == "at_customer":
        customer_id = piece["customer_id"]
    site_id = context.site_id if target == "at_customer" else None
    if event_kind in ("collect", "mark_lost") and status == "at_customer":
        site_id = piece["site_id"]
    batch_id = context.batch_id if target == "in_wash" else None
    if event_kind in ("wash_finish", "wash_fail"):
        batch_id = piece["batch_id"]
    delivery_id = context.delivery_id
    wash_delta = 1 if event_kind == "wash_finish" else 0
    retired_on = scanned_at[:10] if target == "retired" else piece["retired_on"]
    reason = note if target == "retired" else piece["retirement_reason"]
    db.execute(
        "UPDATE pieces SET status = ?, plant_id = ?, customer_id = ?, site_id = ?,"
        " batch_id = ?, delivery_id = ?, wash_count = wash_count + ?,"
        " last_scan_at = ?, last_location = ?, retired_on = ?, retirement_reason = ?"
        " WHERE id = ?",
        (
            target,
            plant_id if target != "at_customer" else piece["plant_id"],
            customer_id,
            site_id,
            batch_id if target == "in_wash" else None,
            delivery_id,
            wash_delta,
            scanned_at,
            _location_label(event_kind, target, context),
            retired_on,
            reason,
            piece["id"],
        ),
    )
    db.execute(
        "INSERT INTO piece_events (piece_id, event_kind, from_status, to_status,"
        " plant_id, customer_id, site_id, batch_id, delivery_id, scanned_at,"
        " actor, source, note, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            piece["id"],
            event_kind,
            status,
            target,
            plant_id,
            customer_id,
            site_id,
            batch_id,
            delivery_id,
            scanned_at,
            actor,
            source,
            v.optional_text(note, "note", 500),
            utc_now(),
        ),
    )
    if event_kind == "mark_lost":
        _open_loss(db, actor, piece, scanned_at)
    if event_kind == "found":
        db.execute(
            "UPDATE piece_losses SET status = 'recovered', recovered_on = ?"
            " WHERE piece_id = ? AND status = 'declared'",
            (scanned_at[:10], piece["id"]),
        )
    db.audit(
        actor,
        f"piece.{event_kind}",
        "piece",
        int(piece["id"]),
        {"tag": piece["tag"], "from": status, "to": target},
    )
    return get_piece(db, str(piece["tag"]))


def _open_loss(db: Database, actor: str, piece: Row, scanned_at: str) -> None:
    item = db.query_one("SELECT replacement_cents FROM items WHERE id = ?", (piece["item_id"],))
    last_seen = piece["last_scan_at"]
    days = 0
    if last_seen:
        days = max(
            0,
            (date.fromisoformat(scanned_at[:10]) - date.fromisoformat(str(last_seen)[:10])).days,
        )
    db.execute(
        "INSERT INTO piece_losses (piece_id, customer_id, site_id, declared_on,"
        " last_seen_at, days_missing, replacement_cents, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            piece["id"],
            piece["customer_id"],
            piece["site_id"],
            scanned_at[:10],
            last_seen,
            days,
            int(item["replacement_cents"]) if item else 0,
            actor,
            utc_now(),
        ),
    )


@mutation
def move_piece(
    db: Database,
    actor: str,
    tag: str,
    event_kind: str,
    plant_code: str | None = None,
    customer_code: str | None = None,
    site_code: str | None = None,
    batch_code: str | None = None,
    delivery_code: str | None = None,
    scanned_at: str | None = None,
    note: str = "",
) -> Row:
    """Move one piece by a named event; anomalies raise, nothing moves."""
    event_kind = v.require_choice(event_kind, EVENT_KINDS, "event kind")
    if event_kind == "retire":
        note = v.require_choice(note, RETIREMENT_REASONS, "retirement reason")
    piece = get_piece(db, tag)
    context = resolve_context(db, plant_code, customer_code, site_code, batch_code, delivery_code)
    outcome, detail = classify_event(db, piece, event_kind, context)
    if outcome != "accepted":
        raise StateError(f"cannot {event_kind} piece {tag}: {detail}")
    stamp = v.parse_moment(scanned_at, "scanned at").isoformat() if scanned_at else utc_now()
    if piece["last_scan_at"] and stamp < str(piece["last_scan_at"]):
        raise ConflictError(
            f"scan at {stamp} is before the piece's last scan "
            f"{piece['last_scan_at']}; clocks or tags are wrong"
        )
    return apply_event(db, actor, piece, event_kind, context, stamp, note)


def piece_history(db: Database, tag: str, limit: int = 500) -> list[Row]:
    """Every recorded event for one piece, oldest first."""
    piece = get_piece(db, tag)
    v.require_int(limit, "limit", 1, 10000)
    return db.query(
        "SELECT e.*, pl.code AS plant_code, cu.code AS customer_code,"
        " s.code AS site_code, b.code AS batch_code, d.code AS delivery_code"
        " FROM piece_events e"
        " LEFT JOIN plants pl ON pl.id = e.plant_id"
        " LEFT JOIN customers cu ON cu.id = e.customer_id"
        " LEFT JOIN customer_sites s ON s.id = e.site_id"
        " LEFT JOIN wash_batches b ON b.id = e.batch_id"
        " LEFT JOIN deliveries d ON d.id = e.delivery_id"
        " WHERE e.piece_id = ? ORDER BY e.scanned_at, e.id LIMIT ?",
        (piece["id"], limit),
    )
