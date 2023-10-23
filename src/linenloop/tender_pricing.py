"""Tender pricing build-up: price from cost drivers, not from hope.

A build-up is a coded, versioned calculation: annual cost lines by
driver (labour, chemicals, energy, transport, linen capital,
overhead), a contingency percentage, a target margin, and an explicit
discount. The arithmetic order is fixed and stated -- contingency on
cost, price rounded up to reach the target margin, discount off that
price, margin recomputed on the discounted price -- so two people
pricing the same tender get the same number and can see where a
discount ate the margin. Drafts are editable; finalising freezes a
build-up and supersedes the tender's previous final, because the
price submitted must remain the price that was approved.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import NotFoundError, StateError
from linenloop.records import list_coded
from linenloop.tenders import get_tender
from linenloop.tenders_common import bps_of, fetch_coded, margin_bps, new_coded, price_for_margin

DRIVERS = (
    "labour",
    "chemicals",
    "energy",
    "transport",
    "linen_capital",
    "maintenance",
    "overhead",
    "other",
)
BUILDUP_STATUSES = ("draft", "final", "superseded")
_SELECT = (
    "SELECT b.*, t.code AS tender_code FROM tender_price_buildups b"
    " JOIN tender_opportunities t ON t.id = b.tender_id WHERE b.code = ?"
)


def _recompute(db: Database, buildup: Row) -> Row:
    """Recompute totals from cost lines; the one arithmetic order."""
    lines = db.query(
        "SELECT amount_cents FROM tender_cost_lines WHERE buildup_id = ?", (buildup["id"],)
    )
    cost = sum(int(row["amount_cents"]) for row in lines)
    contingency = bps_of(cost, int(buildup["contingency_bps"]))
    total_cost = cost + contingency
    before = price_for_margin(total_cost, int(buildup["target_margin_bps"])) if cost else 0
    discount = bps_of(before, int(buildup["discount_bps"]))
    price = before - discount
    margin = margin_bps(price, total_cost) if price > 0 else None
    db.execute(
        "UPDATE tender_price_buildups SET annual_cost_cents = ?, contingency_cents = ?,"
        " price_before_discount_cents = ?, discount_cents = ?, annual_price_cents = ?,"
        " margin_bps = ? WHERE id = ?",
        (cost, contingency, before, discount, price, margin, buildup["id"]),
    )
    return get_buildup(db, str(buildup["code"]))


@mutation
def create_buildup(
    db: Database,
    actor: str,
    code: str,
    tender_code: str,
    contingency_bps: int = 500,
    target_margin_bps: int = 2000,
    discount_bps: int = 0,
) -> Row:
    code = new_coded(db, "tender_price_buildups", code, "price build-up", "build-up code")
    tender = get_tender(db, tender_code)
    v.require_int(contingency_bps, "contingency basis points", 0, 10000)
    v.require_int(target_margin_bps, "target margin basis points", -9999, 9999)
    v.require_int(discount_bps, "discount basis points", 0, 9999)
    cursor = db.execute(
        "INSERT INTO tender_price_buildups (code, tender_id, contingency_bps,"
        " target_margin_bps, discount_bps, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (code, tender["id"], contingency_bps, target_margin_bps, discount_bps, actor, utc_now()),
    )
    db.audit(
        actor,
        "tender.buildup_create",
        "tender",
        int(tender["id"]),
        {"code": code, "tender": tender_code},
    )
    _ = cursor
    return get_buildup(db, code)


def get_buildup(db: Database, code: str) -> Row:
    return fetch_coded(db, _SELECT, code, "price build-up", "build-up code")


def list_buildups(
    db: Database, tender_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    if status is not None:
        status = v.require_choice(status, BUILDUP_STATUSES, "status")
    if tender_code is None:
        return list_coded(db, "tender_price_buildups", limit, ("status", status))
    tender = get_tender(db, tender_code)
    v.require_int(limit, "limit", 1, 10000)
    return db.query(
        "SELECT b.*, t.code AS tender_code FROM tender_price_buildups b"
        " JOIN tender_opportunities t ON t.id = b.tender_id"
        " WHERE b.tender_id = ? AND (? IS NULL OR b.status = ?) ORDER BY b.code LIMIT ?",
        (tender["id"], status, status, limit),
    )


def _require_draft(buildup: Row) -> None:
    if buildup["status"] != "draft":
        raise StateError(f"build-up {buildup['code']} is {buildup['status']}; only drafts change")


@mutation
def add_cost_line(
    db: Database,
    actor: str,
    code: str,
    driver: str,
    quantity: int,
    unit_cost_cents: int,
    description: str = "",
) -> Row:
    """Add or replace one annual cost-driver line, then recompute."""
    buildup = get_buildup(db, code)
    _require_draft(buildup)
    driver = v.require_choice(driver, DRIVERS, "cost driver")
    v.require_int(quantity, "quantity", 1, 10**9)
    v.require_int(unit_cost_cents, "unit cost", minimum=0)
    description = v.optional_text(description, "description")
    db.execute(
        "INSERT INTO tender_cost_lines (buildup_id, driver, description, quantity,"
        " unit_cost_cents, amount_cents) VALUES (?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(buildup_id, driver, description) DO UPDATE SET"
        " quantity = excluded.quantity, unit_cost_cents = excluded.unit_cost_cents,"
        " amount_cents = excluded.amount_cents",
        (buildup["id"], driver, description, quantity, unit_cost_cents, quantity * unit_cost_cents),
    )
    db.audit(
        actor,
        "tender.buildup_line",
        "tender",
        int(buildup["tender_id"]),
        {"code": code, "driver": driver, "amount_cents": quantity * unit_cost_cents},
    )
    return _recompute(db, buildup)


@mutation
def remove_cost_line(
    db: Database, actor: str, code: str, driver: str, description: str = ""
) -> Row:
    buildup = get_buildup(db, code)
    _require_draft(buildup)
    driver = v.require_choice(driver, DRIVERS, "cost driver")
    cursor = db.execute(
        "DELETE FROM tender_cost_lines WHERE buildup_id = ? AND driver = ? AND description = ?",
        (buildup["id"], driver, v.optional_text(description, "description")),
    )
    if cursor.rowcount == 0:
        raise NotFoundError(f"build-up {code} has no {driver} line {description!r}")
    db.audit(
        actor,
        "tender.buildup_line_remove",
        "tender",
        int(buildup["tender_id"]),
        {"code": code, "driver": driver},
    )
    return _recompute(db, buildup)


def list_cost_lines(db: Database, code: str) -> list[Row]:
    buildup = get_buildup(db, code)
    return db.query(
        "SELECT driver, description, quantity, unit_cost_cents, amount_cents"
        " FROM tender_cost_lines WHERE buildup_id = ? ORDER BY driver, description",
        (buildup["id"],),
    )


@mutation
def set_buildup_terms(
    db: Database,
    actor: str,
    code: str,
    contingency_bps: int | None = None,
    target_margin_bps: int | None = None,
    discount_bps: int | None = None,
) -> Row:
    """Adjust contingency, target margin or discount on a draft."""
    buildup = get_buildup(db, code)
    _require_draft(buildup)
    terms = {
        "contingency_bps": (contingency_bps, 0, 10000),
        "target_margin_bps": (target_margin_bps, -9999, 9999),
        "discount_bps": (discount_bps, 0, 9999),
    }
    changed = {name: value for name, (value, _, _) in terms.items() if value is not None}
    if not changed:
        raise StateError("no build-up terms supplied to change")
    for name, value in changed.items():
        _, low, high = terms[name]
        v.require_int(value, name.replace("_", " "), low, high)
        db.execute(
            f"UPDATE tender_price_buildups SET {name} = ? WHERE id = ?",  # noqa: S608
            (value, buildup["id"]),
        )
    db.audit(
        actor,
        "tender.buildup_terms",
        "tender",
        int(buildup["tender_id"]),
        {"code": code, **changed},
    )
    return _recompute(db, get_buildup(db, code))


@mutation
def finalise_buildup(db: Database, actor: str, code: str) -> Row:
    """Freeze a draft as the tender's price, superseding the old final."""
    buildup = get_buildup(db, code)
    _require_draft(buildup)
    if not list_cost_lines(db, code):
        raise StateError(f"build-up {code} has no cost lines; price something first")
    db.execute(
        "UPDATE tender_price_buildups SET status = 'superseded'"
        " WHERE tender_id = ? AND status = 'final'",
        (buildup["tender_id"],),
    )
    db.execute(
        "UPDATE tender_price_buildups SET status = 'final', finalised_at = ? WHERE id = ?",
        (utc_now(), buildup["id"]),
    )
    db.audit(
        actor,
        "tender.buildup_finalise",
        "tender",
        int(buildup["tender_id"]),
        {
            "code": code,
            "annual_price_cents": buildup["annual_price_cents"],
            "margin_bps": buildup["margin_bps"],
        },
    )
    return get_buildup(db, code)


def buildup_summary(db: Database, code: str) -> Row:
    """Build-up with driver shares and per-piece price, for review."""
    buildup = get_buildup(db, code)
    tender = get_tender(db, str(buildup["tender_code"]))
    lines = list_cost_lines(db, code)
    cost = int(buildup["annual_cost_cents"])
    by_driver: dict[str, int] = {}
    for line in lines:
        by_driver[str(line["driver"])] = by_driver.get(str(line["driver"]), 0) + int(
            line["amount_cents"]
        )
    pieces = int(tender["estimated_pieces"])
    price = int(buildup["annual_price_cents"])
    return {
        **buildup,
        "lines": lines,
        "driver_shares": [
            {
                "driver": driver,
                "amount_cents": amount,
                "share_bps": amount * 10000 // cost if cost else None,
            }
            for driver, amount in sorted(by_driver.items())
        ],
        "total_cost_cents": cost + int(buildup["contingency_cents"]),
        "term_value_cents": price * int(tender["term_months"]) // 12,
        "price_per_piece_cents": round(price / pieces, 2) if pieces else None,
        "margin_after_discount_bps": buildup["margin_bps"],
        "discount_erodes_margin_bps": (
            int(buildup["target_margin_bps"]) - int(buildup["margin_bps"])
            if buildup["margin_bps"] is not None
            else None
        ),
    }


def price_sensitivity(db: Database, code: str, discount_steps_bps: list[int]) -> list[Row]:
    """Price and margin at candidate discounts, without mutating the draft.

    The negotiation table: what each extra point of discount does to
    annual price and margin, computed from the frozen cost base.
    """
    buildup = get_buildup(db, code)
    if not discount_steps_bps:
        raise StateError("at least one candidate discount is required")
    total_cost = int(buildup["annual_cost_cents"]) + int(buildup["contingency_cents"])
    before = int(buildup["price_before_discount_cents"])
    rows = []
    for step in discount_steps_bps:
        v.require_int(step, "candidate discount basis points", 0, 9999)
        discount = bps_of(before, step)
        price = before - discount
        rows.append(
            {
                "discount_bps": step,
                "discount_cents": discount,
                "annual_price_cents": price,
                "margin_bps": margin_bps(price, total_cost) if price > 0 else None,
            }
        )
    return rows


def compare_buildups(db: Database, code: str, other_code: str) -> Row:
    """Two build-ups side by side: where the price moved and why.

    Driver deltas are stated per driver so a price change between
    versions reads as labour/transport/etc., not as one unexplained
    jump in the total.
    """
    first, second = get_buildup(db, code), get_buildup(db, other_code)

    def by_driver(buildup_code: str) -> dict[str, int]:
        totals: dict[str, int] = {}
        for line in list_cost_lines(db, buildup_code):
            driver = str(line["driver"])
            totals[driver] = totals.get(driver, 0) + int(line["amount_cents"])
        return totals

    first_drivers, second_drivers = by_driver(code), by_driver(other_code)
    return {
        "buildup_code": code,
        "other_code": other_code,
        "annual_cost_delta_cents": int(second["annual_cost_cents"])
        - int(first["annual_cost_cents"]),
        "annual_price_delta_cents": int(second["annual_price_cents"])
        - int(first["annual_price_cents"]),
        "margin_delta_bps": (
            int(second["margin_bps"]) - int(first["margin_bps"])
            if first["margin_bps"] is not None and second["margin_bps"] is not None
            else None
        ),
        "driver_deltas": [
            {
                "driver": driver,
                "delta_cents": second_drivers.get(driver, 0) - first_drivers.get(driver, 0),
            }
            for driver in sorted(set(first_drivers) | set(second_drivers))
        ],
    }
