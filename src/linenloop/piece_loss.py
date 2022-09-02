"""Piece-level loss attribution: whose pieces go missing, and the cost.

Pooled loss rates say a customer loses two percent; piece losses say
which pieces, how long they had been out, what they cost to replace,
and whether they came back. Declaring a loss is a deliberate act with
a threshold (a piece unseen at a customer for N days), never an
automatic write-off, and recovery closes the record rather than
deleting it so the recovery rate stays honest.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.customers import get_customer
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError
from linenloop.piece_lifecycle import move_piece
from linenloop.pieces import get_piece

LOSS_STATUSES = ("declared", "recovered", "written_off")

_SELECT = (
    "SELECT l.*, p.tag, i.code AS item_code, cu.code AS customer_code,"
    " s.code AS site_code FROM piece_losses l"
    " JOIN pieces p ON p.id = l.piece_id JOIN items i ON i.id = p.item_id"
    " LEFT JOIN customers cu ON cu.id = l.customer_id"
    " LEFT JOIN customer_sites s ON s.id = l.site_id"
)


def loss_candidates(db: Database, as_of: str, days: int = 45) -> list[Row]:
    """Pieces at a customer unseen for ``days``: declare or chase."""
    day = v.parse_date(as_of, "as of")
    v.require_int(days, "days", 1, 3650)
    return db.query(
        "SELECT p.tag, i.code AS item_code, cu.code AS customer_code,"
        " s.code AS site_code, p.last_scan_at,"
        " CAST(julianday(?) - julianday(p.last_scan_at) AS INTEGER) AS days_unseen,"
        " i.replacement_cents"
        " FROM pieces p JOIN items i ON i.id = p.item_id"
        " LEFT JOIN customers cu ON cu.id = p.customer_id"
        " LEFT JOIN customer_sites s ON s.id = p.site_id"
        " WHERE p.status = 'at_customer' AND p.last_scan_at IS NOT NULL"
        "   AND julianday(?) - julianday(p.last_scan_at) >= ?"
        " ORDER BY days_unseen DESC, p.tag",
        (day.isoformat(), day.isoformat(), days),
    )


@mutation
def declare_losses(
    db: Database,
    actor: str,
    as_of: str,
    days: int = 45,
    customer_code: str | None = None,
) -> dict[str, object]:
    """Declare every candidate lost (optionally one customer's only)."""
    candidates = loss_candidates(db, as_of, days)
    if customer_code:
        get_customer(db, customer_code)
        candidates = [row for row in candidates if row["customer_code"] == customer_code]
    stamp = f"{v.parse_date(as_of, 'as of').isoformat()}T00:00:00"
    declared = []
    for row in candidates:
        move_piece(db, actor, str(row["tag"]), "mark_lost", scanned_at=stamp)
        declared.append(
            {
                "tag": row["tag"],
                "customer_code": row["customer_code"],
                "site_code": row["site_code"],
                "days_unseen": row["days_unseen"],
                "replacement_cents": row["replacement_cents"],
            }
        )
    return {
        "as_of": as_of,
        "threshold_days": days,
        "declared": len(declared),
        "replacement_cents": sum(int(row["replacement_cents"]) for row in declared),
        "pieces": declared,
    }


@mutation
def write_off_loss(db: Database, actor: str, tag: str, on: str | None = None) -> Row:
    """Write a declared loss off the fleet; the piece retires as lost."""
    piece = get_piece(db, tag)
    if piece["status"] != "lost":
        raise StateError(f"piece {tag} is {piece['status']}, not lost")
    stamp = f"{v.parse_date(on, 'on').isoformat()}T00:00:00" if on else None
    move_piece(db, actor, tag, "retire", scanned_at=stamp, note="lost_write_off")
    db.execute(
        "UPDATE piece_losses SET status = 'written_off' WHERE piece_id = ? AND status = 'declared'",
        (piece["id"],),
    )
    return get_piece(db, tag)


def list_losses(
    db: Database,
    customer_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    if status is not None:
        status = v.require_choice(status, LOSS_STATUSES, "status")
    v.require_int(limit, "limit", 1, 10000)
    return db.query(
        _SELECT + " WHERE (? IS NULL OR cu.code = ?) AND (? IS NULL OR l.status = ?)"
        " ORDER BY l.declared_on DESC, p.tag LIMIT ?",
        (customer_code, customer_code, status, status, limit),
    )


def loss_attribution(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Losses declared in a period by customer, site and item.

    ``loss_rate_percent`` divides declared losses by pieces delivered
    to that customer in the same period -- the denominator that makes
    customers comparable -- and is null where nothing was delivered.
    """
    start, end = v.parse_period(period_start, period_end)
    return db.query(
        "SELECT cu.code AS customer_code, s.code AS site_code,"
        " i.code AS item_code, COUNT(*) AS losses,"
        " SUM(CASE WHEN l.status = 'recovered' THEN 1 ELSE 0 END) AS recovered,"
        " SUM(CASE WHEN l.status = 'written_off' THEN 1 ELSE 0 END) AS written_off,"
        " SUM(l.replacement_cents) AS replacement_cents,"
        " ROUND(AVG(l.days_missing), 1) AS average_days_missing,"
        " (SELECT COUNT(*) FROM piece_events e WHERE e.event_kind = 'deliver'"
        "   AND e.customer_id = l.customer_id"
        "   AND substr(e.scanned_at, 1, 10) BETWEEN ? AND ?) AS delivered_pieces"
        " FROM piece_losses l JOIN pieces p ON p.id = l.piece_id"
        " JOIN items i ON i.id = p.item_id"
        " LEFT JOIN customers cu ON cu.id = l.customer_id"
        " LEFT JOIN customer_sites s ON s.id = l.site_id"
        " WHERE l.declared_on BETWEEN ? AND ?"
        " GROUP BY cu.code, s.code, i.code"
        " ORDER BY replacement_cents DESC, cu.code",
        (start.isoformat(), end.isoformat(), start.isoformat(), end.isoformat()),
    )


def recovery_report(db: Database) -> dict[str, object]:
    """Declared, recovered and written-off totals with the recovery rate."""
    rows = db.query(
        "SELECT status, COUNT(*) AS losses,"
        " COALESCE(SUM(replacement_cents), 0) AS replacement_cents"
        " FROM piece_losses GROUP BY status"
    )
    by_status = {str(row["status"]): row for row in rows}
    declared = sum(int(row["losses"]) for row in rows)
    recovered = int(by_status.get("recovered", {}).get("losses", 0))
    return {
        "declared_total": declared,
        "still_declared": int(by_status.get("declared", {}).get("losses", 0)),
        "recovered": recovered,
        "written_off": int(by_status.get("written_off", {}).get("losses", 0)),
        "recovery_rate_percent": round(100.0 * recovered / declared, 2) if declared else None,
        "value_at_risk_cents": int(by_status.get("declared", {}).get("replacement_cents", 0)),
        "value_recovered_cents": int(by_status.get("recovered", {}).get("replacement_cents", 0)),
    }


def customer_piece_position(db: Database, customer_code: str) -> list[Row]:
    """Tagged pieces currently with a customer, by site, item, status."""
    customer = get_customer(db, customer_code)
    return db.query(
        "SELECT s.code AS site_code, i.code AS item_code, p.status,"
        " COUNT(*) AS pieces, COALESCE(SUM(i.replacement_cents), 0) AS replacement_cents"
        " FROM pieces p JOIN items i ON i.id = p.item_id"
        " LEFT JOIN customer_sites s ON s.id = p.site_id"
        " WHERE p.customer_id = ?"
        " GROUP BY s.code, i.code, p.status ORDER BY s.code, i.code, p.status",
        (customer["id"],),
    )
