"""Rate cards: negotiated pricing with volume tiers and effective dates.

A rate card is a named price list. Each line prices one item at a minimum
quantity, so a card can charge less per piece once a delivery reaches a
volume tier. Cards are drafted, activated, then retired; an active card's
lines are immutable, because changing a price that past invoices were
generated from would rewrite history. A price change is a new card,
assigned to the contract from its effective date.

Contracts pick up cards through dated assignments. Assignments for one
contract may not overlap, so the price on any given day is unambiguous.
"""

from __future__ import annotations

from linenloop.contracts import get_contract
from linenloop.db import Database, Row, require_actor, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.items import get_item
from linenloop.validation import (
    optional_text,
    parse_date,
    require_choice,
    require_code,
    require_int,
    require_text,
)

CARD_STATUSES = ("draft", "active", "retired")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("retired",),
    "retired": (),
}


def create_card(db: Database, actor: str, code: str, name: str) -> Row:
    actor = require_actor(actor)
    code = require_code(code, "rate card code")
    with db.write():
        if db.query_one("SELECT id FROM rate_cards WHERE code = ?", (code,)):
            raise ConflictError(f"rate card code already exists: {code}")
        cursor = db.execute(
            "INSERT INTO rate_cards (code, name, created_at) VALUES (?, ?, ?)",
            (code, require_text(name, "name"), utc_now()),
        )
        card_id = int(cursor.lastrowid or 0)
        db.audit(actor, "rate_card.create", "rate_card", card_id, {"code": code})
    return get_card(db, code)


def get_card(db: Database, code: str) -> Row:
    row = db.query_one(
        "SELECT rc.*, COUNT(rcl.item_id) AS lines FROM rate_cards rc"
        " LEFT JOIN rate_card_lines rcl ON rcl.card_id = rc.id"
        " WHERE rc.code = ? GROUP BY rc.id",
        (require_code(code, "rate card code"),),
    )
    if row is None:
        raise NotFoundError(f"no such rate card: {code}")
    return row


def list_cards(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    require_int(limit, "limit", 1, 10000)
    if status is not None:
        status = require_choice(status, CARD_STATUSES, "status")
    return db.query(
        "SELECT rc.*, COUNT(rcl.item_id) AS lines FROM rate_cards rc"
        " LEFT JOIN rate_card_lines rcl ON rcl.card_id = rc.id"
        " WHERE (? IS NULL OR rc.status = ?) GROUP BY rc.id ORDER BY rc.code LIMIT ?",
        (status, status, limit),
    )


def set_card_line(
    db: Database,
    actor: str,
    card_code: str,
    item_code: str,
    min_quantity: int,
    rental_cents: int,
) -> Row:
    """Set one tier price. Only draft cards can change; see module docstring."""
    actor = require_actor(actor)
    require_int(min_quantity, "minimum quantity", 1, 1000000)
    require_int(rental_cents, "rental price", minimum=0)
    with db.write():
        card = get_card(db, card_code)
        if card["status"] != "draft":
            raise StateError(
                f"rate card {card_code} is {card['status']}; lines change only while draft"
            )
        item = get_item(db, item_code)
        db.execute(
            "INSERT INTO rate_card_lines (card_id, item_id, min_quantity, rental_cents)"
            " VALUES (?, ?, ?, ?)"
            " ON CONFLICT(card_id, item_id, min_quantity)"
            " DO UPDATE SET rental_cents = excluded.rental_cents",
            (card["id"], item["id"], min_quantity, rental_cents),
        )
        db.audit(
            actor,
            "rate_card.line",
            "rate_card",
            int(card["id"]),
            {"item": item_code, "min_quantity": min_quantity, "rental_cents": rental_cents},
        )
    return get_card(db, card_code)


def remove_card_line(
    db: Database, actor: str, card_code: str, item_code: str, min_quantity: int
) -> Row:
    actor = require_actor(actor)
    with db.write():
        card = get_card(db, card_code)
        if card["status"] != "draft":
            raise StateError(
                f"rate card {card_code} is {card['status']}; lines change only while draft"
            )
        item = get_item(db, item_code)
        cursor = db.execute(
            "DELETE FROM rate_card_lines WHERE card_id = ? AND item_id = ? AND min_quantity = ?",
            (card["id"], item["id"], min_quantity),
        )
        if cursor.rowcount == 0:
            raise NotFoundError(
                f"rate card {card_code} has no tier for {item_code} at {min_quantity}"
            )
        db.audit(
            actor,
            "rate_card.line_remove",
            "rate_card",
            int(card["id"]),
            {"item": item_code, "min_quantity": min_quantity},
        )
    return get_card(db, card_code)


def list_card_lines(db: Database, card_code: str) -> list[Row]:
    card = get_card(db, card_code)
    return db.query(
        "SELECT i.code AS item_code, i.name AS item_name, rcl.min_quantity, rcl.rental_cents"
        " FROM rate_card_lines rcl JOIN items i ON i.id = rcl.item_id"
        " WHERE rcl.card_id = ? ORDER BY i.code, rcl.min_quantity",
        (card["id"],),
    )


def set_card_status(db: Database, actor: str, code: str, status: str) -> Row:
    actor = require_actor(actor)
    status = require_choice(status, CARD_STATUSES, "status")
    with db.write():
        card = get_card(db, code)
        current = str(card["status"])
        if status not in _TRANSITIONS[current]:
            raise StateError(f"rate card {code} cannot move from {current} to {status}")
        if status == "active" and int(card["lines"]) == 0:
            raise StateError(f"rate card {code} has no lines; price something first")
        db.execute("UPDATE rate_cards SET status = ? WHERE id = ?", (status, card["id"]))
        db.audit(
            actor, "rate_card.status", "rate_card", int(card["id"]), {"from": current, "to": status}
        )
    return get_card(db, code)


def assign_card(
    db: Database,
    actor: str,
    contract_code: str,
    card_code: str,
    effective_from: str,
    effective_to: str | None = None,
    note: str = "",
) -> Row:
    """Attach a card to a contract for a date range, refusing overlaps."""
    actor = require_actor(actor)
    start = parse_date(effective_from, "effective from")
    end = parse_date(effective_to, "effective to") if effective_to else None
    if end is not None and end < start:
        raise ValidationError("effective to must not be before effective from")
    with db.write():
        contract = get_contract(db, contract_code)
        if contract["status"] == "ended":
            raise StateError(f"contract {contract_code} has ended")
        card = get_card(db, card_code)
        if card["status"] != "active":
            raise StateError(f"rate card {card_code} is {card['status']}; assign an active card")
        overlap = db.query_one(
            "SELECT rc.code AS card_code, cra.effective_from, cra.effective_to"
            " FROM contract_rate_cards cra JOIN rate_cards rc ON rc.id = cra.rate_card_id"
            " WHERE cra.contract_id = ?"
            " AND cra.effective_from <= COALESCE(?, '9999-12-31')"
            " AND COALESCE(cra.effective_to, '9999-12-31') >= ?",
            (contract["id"], end.isoformat() if end else None, start.isoformat()),
        )
        if overlap:
            raise ConflictError(
                f"contract {contract_code} already uses {overlap['card_code']} from"
                f" {overlap['effective_from']} to {overlap['effective_to'] or 'open-ended'};"
                " assignments may not overlap"
            )
        db.execute(
            "INSERT INTO contract_rate_cards (contract_id, rate_card_id, effective_from,"
            " effective_to, note, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                contract["id"],
                card["id"],
                start.isoformat(),
                end.isoformat() if end else None,
                optional_text(note, "note"),
                utc_now(),
            ),
        )
        db.audit(
            actor,
            "rate_card.assign",
            "contract",
            int(contract["id"]),
            {"card": card_code, "from": start.isoformat()},
        )
    return get_contract(db, contract_code)


def list_assignments(db: Database, contract_code: str) -> list[Row]:
    contract = get_contract(db, contract_code)
    return db.query(
        "SELECT rc.code AS card_code, rc.name AS card_name, cra.effective_from,"
        " cra.effective_to, cra.note FROM contract_rate_cards cra"
        " JOIN rate_cards rc ON rc.id = cra.rate_card_id"
        " WHERE cra.contract_id = ? ORDER BY cra.effective_from",
        (contract["id"],),
    )
