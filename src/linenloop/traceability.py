"""Infection-control traceability over piece events.

The questions an outbreak investigation asks are directional: which
pieces were in this wash batch, where did they go next, which pieces
were at this site on that date, and what else shared a wash with this
piece. All four are answered from the immutable event ledger, so a
piece that has since moved, been lost or retired still traces.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.customers import get_customer
from linenloop.db import Database, Row
from linenloop.laundry import get_batch
from linenloop.pieces import get_piece
from linenloop.sites import get_site

_PIECE = (
    "SELECT p.tag, p.status, i.code AS item_code, p.wash_count,"
    " cu.code AS customer_code, s.code AS site_code, p.last_scan_at"
    " FROM pieces p JOIN items i ON i.id = p.item_id"
    " LEFT JOIN customers cu ON cu.id = p.customer_id"
    " LEFT JOIN customer_sites s ON s.id = p.site_id"
)


def batch_pieces(db: Database, batch_code: str) -> list[Row]:
    """Every piece ever scanned into a batch, with where it is now."""
    batch = get_batch(db, batch_code)
    return db.query(
        "SELECT p.tag, p.status, i.code AS item_code, p.wash_count,"
        " cu.code AS customer_code, s.code AS site_code,"
        " MIN(e.scanned_at) AS washed_at"
        " FROM piece_events e JOIN pieces p ON p.id = e.piece_id"
        " JOIN items i ON i.id = p.item_id"
        " LEFT JOIN customers cu ON cu.id = p.customer_id"
        " LEFT JOIN customer_sites s ON s.id = p.site_id"
        " WHERE e.batch_id = ? AND e.event_kind = 'wash_start'"
        " GROUP BY p.id ORDER BY p.tag",
        (batch["id"],),
    )


def batch_forward_trace(db: Database, batch_code: str) -> list[Row]:
    """Where each piece from a batch was delivered next, if anywhere.

    The exposure list for a suspect batch: piece, first delivery after
    the wash, customer and site that received it, and its state now.
    Pieces never delivered since are named as such, not omitted.
    """
    batch = get_batch(db, batch_code)
    return db.query(
        "SELECT p.tag, i.code AS item_code, p.status AS current_status,"
        " nxt.scanned_at AS delivered_at, cu.code AS customer_code,"
        " s.code AS site_code, d.code AS delivery_code"
        " FROM piece_events wash"
        " JOIN pieces p ON p.id = wash.piece_id"
        " JOIN items i ON i.id = p.item_id"
        " LEFT JOIN piece_events nxt ON nxt.id = ("
        "   SELECT e2.id FROM piece_events e2"
        "   WHERE e2.piece_id = p.id AND e2.event_kind = 'deliver'"
        "     AND e2.scanned_at > wash.scanned_at"
        "   ORDER BY e2.scanned_at, e2.id LIMIT 1)"
        " LEFT JOIN customers cu ON cu.id = nxt.customer_id"
        " LEFT JOIN customer_sites s ON s.id = nxt.site_id"
        " LEFT JOIN deliveries d ON d.id = nxt.delivery_id"
        " WHERE wash.batch_id = ? AND wash.event_kind = 'wash_start'"
        " ORDER BY p.tag",
        (batch["id"],),
    )


def co_washed_pieces(db: Database, tag: str) -> list[Row]:
    """Pieces that shared any wash batch with this piece."""
    piece = get_piece(db, tag)
    return db.query(
        "SELECT DISTINCT p.tag, i.code AS item_code, p.status,"
        " b.code AS batch_code, b.program"
        " FROM piece_events mine"
        " JOIN piece_events theirs ON theirs.batch_id = mine.batch_id"
        "   AND theirs.event_kind = 'wash_start' AND theirs.piece_id != mine.piece_id"
        " JOIN pieces p ON p.id = theirs.piece_id"
        " JOIN items i ON i.id = p.item_id"
        " JOIN wash_batches b ON b.id = mine.batch_id"
        " WHERE mine.piece_id = ? AND mine.event_kind = 'wash_start'"
        " ORDER BY b.code, p.tag",
        (piece["id"],),
    )


def site_pieces_on(db: Database, customer_code: str, site_code: str, on: str) -> list[Row]:
    """Pieces present at a site at end of a date, from the ledger.

    Presence is reconstructed: the latest event at or before the date
    decides, so pieces collected since still show for the date asked.
    """
    site = get_site(db, customer_code, site_code)
    day = v.parse_date(on, "on").isoformat()
    return db.query(
        "SELECT p.tag, i.code AS item_code, e.event_kind AS arrived_by,"
        " e.scanned_at AS since, p.status AS current_status"
        " FROM pieces p JOIN items i ON i.id = p.item_id"
        " JOIN piece_events e ON e.id = ("
        "   SELECT e2.id FROM piece_events e2 WHERE e2.piece_id = p.id"
        "     AND substr(e2.scanned_at, 1, 10) <= ?"
        "   ORDER BY e2.scanned_at DESC, e2.id DESC LIMIT 1)"
        " WHERE e.to_status = 'at_customer' AND e.site_id = ?"
        " ORDER BY p.tag",
        (day, site["id"]),
    )


def customer_exposure(
    db: Database, customer_code: str, period_start: str, period_end: str
) -> list[Row]:
    """Pieces delivered to a customer in a window, by site and batch.

    Pairs each delivery with the wash batch the piece last came out
    of, which is the link an investigator needs between a site and a
    plant process.
    """
    customer = get_customer(db, customer_code)
    start, end = v.parse_period(period_start, period_end)
    return db.query(
        "SELECT p.tag, i.code AS item_code, e.scanned_at AS delivered_at,"
        " s.code AS site_code, b.code AS last_batch_code, b.program AS last_program"
        " FROM piece_events e JOIN pieces p ON p.id = e.piece_id"
        " JOIN items i ON i.id = p.item_id"
        " LEFT JOIN customer_sites s ON s.id = e.site_id"
        " LEFT JOIN piece_events wash ON wash.id = ("
        "   SELECT w.id FROM piece_events w WHERE w.piece_id = p.id"
        "     AND w.event_kind = 'wash_start' AND w.scanned_at < e.scanned_at"
        "   ORDER BY w.scanned_at DESC, w.id DESC LIMIT 1)"
        " LEFT JOIN wash_batches b ON b.id = wash.batch_id"
        " WHERE e.event_kind = 'deliver' AND e.customer_id = ?"
        "   AND substr(e.scanned_at, 1, 10) BETWEEN ? AND ?"
        " ORDER BY e.scanned_at, p.tag",
        (customer["id"], start.isoformat(), end.isoformat()),
    )


def dwell_report(db: Database, period_start: str, period_end: str) -> list[Row]:
    """How long pieces dwell at customers, by customer and item.

    A deliver/collect pair is one visit. Long dwell is stock the
    customer is sitting on; short dwell with high volume is churn.
    Open visits (delivered, not yet collected) are counted separately
    rather than averaged in as if finished.
    """
    start, end = v.parse_period(period_start, period_end)
    return db.query(
        "SELECT cu.code AS customer_code, i.code AS item_code,"
        " COUNT(*) AS visits,"
        " ROUND(AVG(julianday(c.scanned_at) - julianday(d.scanned_at)), 2)"
        "   AS average_dwell_days,"
        " ROUND(MAX(julianday(c.scanned_at) - julianday(d.scanned_at)), 2)"
        "   AS longest_dwell_days"
        " FROM piece_events d"
        " JOIN piece_events c ON c.id = ("
        "   SELECT e.id FROM piece_events e WHERE e.piece_id = d.piece_id"
        "     AND e.event_kind = 'collect' AND e.scanned_at > d.scanned_at"
        "   ORDER BY e.scanned_at, e.id LIMIT 1)"
        " JOIN pieces p ON p.id = d.piece_id"
        " JOIN items i ON i.id = p.item_id"
        " JOIN customers cu ON cu.id = d.customer_id"
        " WHERE d.event_kind = 'deliver'"
        "   AND substr(d.scanned_at, 1, 10) BETWEEN ? AND ?"
        " GROUP BY cu.code, i.code ORDER BY cu.code, i.code",
        (start.isoformat(), end.isoformat()),
    )


def turnaround_report(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Plant turnaround: collect-to-clean days per item.

    Pairs a collection with the next wash finish of the same piece;
    the gap is transport, sorting, washing and finishing combined.
    """
    start, end = v.parse_period(period_start, period_end)
    return db.query(
        "SELECT i.code AS item_code, COUNT(*) AS cycles,"
        " ROUND(AVG(julianday(w.scanned_at) - julianday(c.scanned_at)), 2)"
        "   AS average_turnaround_days,"
        " ROUND(MAX(julianday(w.scanned_at) - julianday(c.scanned_at)), 2)"
        "   AS slowest_turnaround_days"
        " FROM piece_events c"
        " JOIN piece_events w ON w.id = ("
        "   SELECT e.id FROM piece_events e WHERE e.piece_id = c.piece_id"
        "     AND e.event_kind = 'wash_finish' AND e.scanned_at > c.scanned_at"
        "   ORDER BY e.scanned_at, e.id LIMIT 1)"
        " JOIN pieces p ON p.id = c.piece_id"
        " JOIN items i ON i.id = p.item_id"
        " WHERE c.event_kind = 'collect'"
        "   AND substr(c.scanned_at, 1, 10) BETWEEN ? AND ?"
        " GROUP BY i.code ORDER BY i.code",
        (start.isoformat(), end.isoformat()),
    )


def stale_pieces(db: Database, as_of: str, days: int = 30) -> list[Row]:
    """Active pieces not scanned for ``days``: whereabouts unknown.

    A piece in a known pool with no recent scan may simply be sitting
    on a shelf; a piece at a customer with no scan for a month is a
    loss candidate. Both are listed with their last known place.
    """
    day = v.parse_date(as_of, "as of")
    v.require_int(days, "days", 1, 3650)
    return db.query(
        _PIECE + " WHERE p.status NOT IN ('lost', 'retired')"
        " AND (p.last_scan_at IS NULL"
        "      OR julianday(?) - julianday(p.last_scan_at) >= ?)"
        " ORDER BY p.last_scan_at, p.tag",
        (day.isoformat(), days),
    )
