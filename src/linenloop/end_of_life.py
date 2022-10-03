"""Textile end-of-life: disposal routes and mass balance.

Every textile leaving the fleet leaves by a named route -- reuse,
recycling, ragging or landfill -- recorded with its mass. Disposing
a tagged piece retires that piece in the same transaction; disposing
pooled stock draws down the retired pool, refusing quantities the
pool does not hold. The mass balance reconciles what came in
(pieces commissioned and stock received, by weight) against what
went out by route plus what remains, and reports the variance
instead of hiding it.
"""

from __future__ import annotations

from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.items import get_item
from linenloop.records import ensure_new_code, fetch_by_code

ROUTES = ("reuse", "recycle", "rag", "landfill", "donation")
DIVERTED_ROUTES = ("reuse", "recycle", "rag", "donation")


@mutation
def record_disposal(
    db: Database,
    actor: str,
    code: str,
    item_code: str,
    quantity: int,
    route: str,
    disposed_on: str,
    reason: str = "",
    destination: str = "",
    piece_tag: str = "",
) -> Row:
    code = v.require_code(code)
    route = v.require_choice(route, ROUTES, "disposal route")
    disposed = v.parse_date(disposed_on, "disposal date")
    v.require_int(quantity, "quantity", minimum=1)
    ensure_new_code(db, "textile_disposals", code, "disposal")
    item = get_item(db, item_code)
    if piece_tag:
        if quantity != 1:
            raise ValidationError("a tagged-piece disposal is exactly one piece")
        piece = db.query_one("SELECT * FROM pieces WHERE tag = ?", (piece_tag,))
        if piece is None:
            raise ValidationError(f"no such piece: {piece_tag}")
        if int(piece["item_id"]) != int(item["id"]):
            raise ConflictError(f"piece {piece_tag} is not item {item_code}")
        if piece["status"] in ("retired", "lost"):
            raise StateError(f"piece {piece_tag} is already {piece['status']}")
        db.execute(
            "UPDATE pieces SET status = 'retired', retired_on = ?,"
            " retirement_reason = ? WHERE id = ?",
            (disposed.isoformat(), f"{route}: {reason}".strip(), piece["id"]),
        )
    else:
        # Pooled disposals draw on the retired pool: stock must have
        # been retired (or damaged beyond repair) before it can leave.
        row = db.query_one(
            "SELECT COALESCE(SUM(quantity), 0) AS qty FROM stock_balances"
            " WHERE item_id = ? AND location = 'retired'",
            (item["id"],),
        )
        held = int(row["qty"]) if row else 0
        if quantity > held:
            raise ConflictError(
                f"retired pool holds {held} of {item_code}; cannot dispose {quantity}"
            )
        remaining = quantity
        for balance in db.query(
            "SELECT customer_id, plant_id, quantity FROM stock_balances"
            " WHERE item_id = ? AND location = 'retired' AND quantity > 0"
            " ORDER BY plant_id, customer_id",
            (item["id"],),
        ):
            take = min(remaining, int(balance["quantity"]))
            db.execute(
                "UPDATE stock_balances SET quantity = quantity - ?"
                " WHERE item_id = ? AND location = 'retired'"
                " AND customer_id = ? AND plant_id = ?",
                (take, item["id"], balance["customer_id"], balance["plant_id"]),
            )
            remaining -= take
            if remaining == 0:
                break
    weight = quantity * int(item["weight_grams"])
    cursor = db.execute(
        "INSERT INTO textile_disposals (code, item_id, piece_tag, quantity,"
        " weight_grams, route, reason, destination, disposed_on, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            item["id"],
            piece_tag,
            quantity,
            weight,
            route,
            v.optional_text(reason, "reason"),
            v.optional_text(destination, "destination"),
            disposed.isoformat(),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "textile.dispose",
        "textile_disposal",
        int(cursor.lastrowid or 0),
        {"code": code, "item": item_code, "route": route, "quantity": quantity},
    )
    return get_disposal(db, code)


def get_disposal(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        "SELECT d.*, i.code AS item_code FROM textile_disposals d"
        " JOIN items i ON i.id = d.item_id WHERE d.code = ?",
        code,
        "disposal",
    )


def list_disposals(
    db: Database, route: str | None = None, item_code: str | None = None, limit: int = 500
) -> list[Row]:
    v.check_listing(limit)
    rows = db.query(
        "SELECT d.*, i.code AS item_code FROM textile_disposals d"
        " JOIN items i ON i.id = d.item_id ORDER BY d.disposed_on, d.code LIMIT ?",
        (limit,),
    )
    if route is not None:
        rows = [row for row in rows if row["route"] == route]
    if item_code is not None:
        rows = [row for row in rows if row["item_code"] == item_code]
    return rows


def disposal_summary(db: Database, period_start: str, period_end: str) -> dict[str, Any]:
    start, end = v.parse_period(period_start, period_end)
    rows = db.query(
        "SELECT route, SUM(quantity) AS pieces, SUM(weight_grams) AS weight_grams,"
        " COUNT(*) AS disposals FROM textile_disposals"
        " WHERE disposed_on BETWEEN ? AND ? GROUP BY route ORDER BY route",
        (start.isoformat(), end.isoformat()),
    )
    total_weight = sum(int(row["weight_grams"]) for row in rows)
    diverted = sum(int(row["weight_grams"]) for row in rows if row["route"] in DIVERTED_ROUTES)
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "by_route": rows,
        "total_pieces": sum(int(row["pieces"]) for row in rows),
        "total_weight_grams": total_weight,
        "diverted_weight_grams": diverted,
        "diversion_bps": diverted * 10000 // total_weight if total_weight else None,
    }


def _qty(row: Row | None) -> int:
    return int(row["qty"]) if row else 0


def mass_balance(db: Database, item_code: str | None = None) -> list[dict[str, Any]]:
    """In versus out plus remaining, by item, in pieces and grams.

    In: pooled stock received (stock movements into plant from
    purchase) plus tagged pieces commissioned. Out: disposals by
    route plus pieces currently lost. Remaining: pooled balances in
    every location plus active tagged pieces. The variance is
    reported, not forced to zero -- a non-zero variance is exactly
    the signal that stock left by an unrecorded path.
    """
    items = db.query("SELECT id, code, weight_grams FROM items ORDER BY code")
    if item_code is not None:
        items = [row for row in items if row["code"] == get_item(db, item_code)["code"]]
    result: list[dict[str, Any]] = []
    for item in items:
        received = db.query_one(
            "SELECT COALESCE(SUM(quantity), 0) AS qty FROM stock_movements"
            " WHERE item_id = ? AND to_location = 'plant'"
            " AND from_location = 'external'",
            (item["id"],),
        )
        commissioned = db.query_one(
            "SELECT COUNT(*) AS qty FROM pieces WHERE item_id = ?", (item["id"],)
        )
        disposed = db.query_one(
            "SELECT COALESCE(SUM(quantity), 0) AS qty,"
            " COALESCE(SUM(weight_grams), 0) AS grams FROM textile_disposals"
            " WHERE item_id = ?",
            (item["id"],),
        )
        lost = db.query_one(
            "SELECT COUNT(*) AS qty FROM pieces WHERE item_id = ? AND status = 'lost'",
            (item["id"],),
        )
        pooled = db.query_one(
            "SELECT COALESCE(SUM(quantity), 0) AS qty FROM stock_balances WHERE item_id = ?",
            (item["id"],),
        )
        active_pieces = db.query_one(
            "SELECT COUNT(*) AS qty FROM pieces WHERE item_id = ?"
            " AND status NOT IN ('retired', 'lost')",
            (item["id"],),
        )
        weight = int(item["weight_grams"])
        in_pieces = _qty(received) + _qty(commissioned)
        out_pieces = _qty(disposed) + _qty(lost)
        remaining = _qty(pooled) + _qty(active_pieces)
        result.append(
            {
                "item_code": item["code"],
                "in_pieces": in_pieces,
                "disposed_pieces": _qty(disposed),
                "disposed_weight_grams": int(disposed["grams"]) if disposed else 0,
                "lost_pieces": _qty(lost),
                "remaining_pieces": remaining,
                "variance_pieces": in_pieces - out_pieces - remaining,
                "variance_grams": (in_pieces - out_pieces - remaining) * weight,
            }
        )
    return result
