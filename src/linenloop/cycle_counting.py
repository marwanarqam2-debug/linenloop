"""Cycle counting: count a little, often, where the value moves.

Items are classed ABC by annual movement value (pieces moved times
replacement cost): A items are the top ~80% of value and count monthly,
B quarterly, C half-yearly. A count snapshots the system quantity when
planned, records the physical count, and only an approver other than
the counter may apply the variances as stock adjustments -- the person
who counted a shortage does not get to write it off alone.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.inventory import adjust_stock
from linenloop.plants import get_plant
from linenloop.records import check_transition, ensure_new_code, fetch_by_code

COUNT_STATUSES = ("planned", "counting", "pending_approval", "approved", "cancelled")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("counting", "cancelled"),
    "counting": ("pending_approval", "cancelled"),
    "pending_approval": ("approved", "counting", "cancelled"),
    "approved": (),
    "cancelled": (),
}
ABC_FREQUENCY_DAYS = {"A": 30, "B": 90, "C": 180}
_SELECT = (
    "SELECT cc.*, p.code AS plant_code, COUNT(l.item_id) AS lines,"
    " SUM(CASE WHEN l.counted_quantity IS NOT NULL THEN 1 ELSE 0 END) AS counted_lines"
    " FROM cycle_counts cc LEFT JOIN plants p ON p.id = cc.plant_id"
    " LEFT JOIN cycle_count_lines l ON l.count_id = cc.id"
)


@dataclass(frozen=True)
class AbcItem:
    item_code: str
    annual_value_cents: int
    abc_class: str
    share_percent: float


def classify_abc(values: dict[str, int]) -> list[AbcItem]:
    """Class items by cumulative share of annual movement value."""
    for code, value in values.items():
        if value < 0:
            raise ConflictError(f"annual value for {code} must not be negative")
    total = sum(values.values())
    ranked = sorted(values.items(), key=lambda item: (-item[1], item[0]))
    result: list[AbcItem] = []
    cumulative = 0
    for code, value in ranked:
        share_before = cumulative / total if total else 0.0
        cumulative += value
        if total == 0 or share_before >= 0.95:
            abc = "C"
        elif share_before < 0.80:
            abc = "A"
        else:
            abc = "B"
        result.append(
            AbcItem(
                item_code=code,
                annual_value_cents=value,
                abc_class=abc,
                share_percent=round(100 * value / total, 2) if total else 0.0,
            )
        )
    return result


def abc_classes(db: Database, as_of: str | None = None) -> list[Row]:
    """ABC class per item from the last year of stock movements."""
    on = v.parse_date(as_of, "as-of date") if as_of else date.today()
    since = (on - timedelta(days=365)).isoformat()
    rows = db.query(
        "SELECT i.code AS item_code, i.replacement_cents,"
        " COALESCE(SUM(m.quantity), 0) AS moved"
        " FROM items i LEFT JOIN stock_movements m ON m.item_id = i.id"
        "   AND substr(m.created_at, 1, 10) >= ?"
        " WHERE i.status != 'retired' GROUP BY i.id",
        (since,),
    )
    values = {
        str(row["item_code"]): int(row["moved"]) * int(row["replacement_cents"]) for row in rows
    }
    return [
        {
            "item_code": item.item_code,
            "annual_value_cents": item.annual_value_cents,
            "abc_class": item.abc_class,
            "share_percent": item.share_percent,
            "count_frequency_days": ABC_FREQUENCY_DAYS[item.abc_class],
        }
        for item in classify_abc(values)
    ]


@mutation
def plan_count(
    db: Database,
    actor: str,
    code: str,
    planned_on: str,
    plant_code: str | None = None,
    abc_class: str | None = None,
    location: str = "plant",
) -> Row:
    """Plan a count of one ABC class (or all) at a plant pool."""
    code = v.require_code(code, "count code")
    planned = v.parse_date(planned_on, "planned date")
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else None
    if abc_class is not None:
        abc_class = v.require_choice(abc_class, ("a", "b", "c"), "ABC class").upper()
    location = v.require_choice(location, ("plant", "wash", "repair", "transit"), "count location")
    classes = {str(row["item_code"]): str(row["abc_class"]) for row in abc_classes(db)}
    ensure_new_code(db, "cycle_counts", code, "cycle count")
    cursor = db.execute(
        "INSERT INTO cycle_counts (code, plant_id, planned_on, created_at) VALUES (?, ?, ?, ?)",
        (code, plant_id, planned.isoformat(), utc_now()),
    )
    count_id = int(cursor.lastrowid or 0)
    balances = db.query(
        "SELECT b.item_id, i.code AS item_code, b.quantity FROM stock_balances b"
        " JOIN items i ON i.id = b.item_id"
        " WHERE b.location = ? AND b.plant_id = ? AND b.customer_id = 0"
        " ORDER BY i.code",
        (location, plant_id or 0),
    )
    added = 0
    for balance_row in balances:
        item_class = classes.get(str(balance_row["item_code"]), "C")
        if abc_class and item_class != abc_class:
            continue
        db.execute(
            "INSERT INTO cycle_count_lines (count_id, item_id, location, system_quantity,"
            " abc_class) VALUES (?, ?, ?, ?, ?)",
            (count_id, balance_row["item_id"], location, balance_row["quantity"], item_class),
        )
        added += 1
    if added == 0:
        raise ConflictError(
            f"no stock lines to count for class {abc_class or 'all'} at"
            f" {plant_code or 'the unassigned pool'} {location}"
        )
    db.audit(actor, "cycle_count.plan", "cycle_count", count_id, {"code": code, "lines": added})
    return get_count(db, code)


def get_count(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        f"{_SELECT} WHERE cc.code = ? GROUP BY cc.id",
        code,
        "cycle count",
        "count code",
    )


def list_counts(db: Database, status: str | None = None) -> list[Row]:
    if status is not None:
        status = v.require_choice(status, COUNT_STATUSES, "status")
    return db.query(
        f"{_SELECT} WHERE (? IS NULL OR cc.status = ?) GROUP BY cc.id"
        " ORDER BY cc.planned_on, cc.code",
        (status, status),
    )


def count_lines(db: Database, code: str) -> list[Row]:
    count = get_count(db, code)
    return db.query(
        "SELECT l.*, i.code AS item_code, i.replacement_cents,"
        " CASE WHEN l.counted_quantity IS NULL THEN NULL"
        "      ELSE l.counted_quantity - l.system_quantity END AS variance,"
        " CASE WHEN l.counted_quantity IS NULL THEN NULL"
        "      ELSE (l.counted_quantity - l.system_quantity) * i.replacement_cents"
        " END AS variance_value_cents"
        " FROM cycle_count_lines l JOIN items i ON i.id = l.item_id"
        " WHERE l.count_id = ? ORDER BY l.abc_class, i.code",
        (count["id"],),
    )


@mutation
def record_count(db: Database, actor: str, code: str, counted: dict[str, int]) -> Row:
    count = get_count(db, code)
    if count["status"] not in ("planned", "counting"):
        raise StateError(f"cycle count {code} is {count['status']}; counting is closed")
    if not counted:
        raise ConflictError("record at least one counted quantity")
    lines = {str(line["item_code"]): line for line in count_lines(db, code)}
    for item_code, quantity in sorted(counted.items()):
        if item_code not in lines:
            raise ConflictError(f"cycle count {code} has no line for {item_code}")
        v.require_int(quantity, f"counted {item_code}", 0, 1000000)
        db.execute(
            "UPDATE cycle_count_lines SET counted_quantity = ?"
            " WHERE count_id = ? AND item_id = ? AND location = ?",
            (quantity, count["id"], lines[item_code]["item_id"], lines[item_code]["location"]),
        )
    db.execute(
        "UPDATE cycle_counts SET status = 'counting', counted_by = ? WHERE id = ?",
        (actor, count["id"]),
    )
    db.audit(actor, "cycle_count.record", "cycle_count", int(count["id"]), {"lines": len(counted)})
    return get_count(db, code)


@mutation
def submit_count(db: Database, actor: str, code: str) -> Row:
    count = get_count(db, code)
    check_transition(str(count["status"]), "pending_approval", _TRANSITIONS, "cycle count", code)
    uncounted = [line for line in count_lines(db, code) if line["counted_quantity"] is None]
    if uncounted:
        names = ", ".join(str(line["item_code"]) for line in uncounted)
        raise ConflictError(f"cycle count {code} still has uncounted lines: {names}")
    db.execute("UPDATE cycle_counts SET status = 'pending_approval' WHERE id = ?", (count["id"],))
    db.audit(actor, "cycle_count.submit", "cycle_count", int(count["id"]), {"code": code})
    return get_count(db, code)


@mutation
def approve_count(db: Database, actor: str, code: str) -> Row:
    """Apply variances as stock adjustments; approver != counter."""
    count = get_count(db, code)
    check_transition(str(count["status"]), "approved", _TRANSITIONS, "cycle count", code)
    if actor == count["counted_by"]:
        raise ConflictError(
            "the person who counted cannot approve the variances; approval needs a second person"
        )
    for line in count_lines(db, code):
        variance = int(line["variance"] or 0)
        if variance:
            adjust_stock(
                db,
                actor,
                str(line["item_code"]),
                str(line["location"]),
                variance,
                reason=f"cycle count {code}",
                plant_code=count["plant_code"],
            )
    db.execute(
        "UPDATE cycle_counts SET status = 'approved', approved_by = ? WHERE id = ?",
        (actor, count["id"]),
    )
    db.audit(actor, "cycle_count.approve", "cycle_count", int(count["id"]), {"code": code})
    return get_count(db, code)


@mutation
def cancel_count(db: Database, actor: str, code: str) -> Row:
    count = get_count(db, code)
    check_transition(str(count["status"]), "cancelled", _TRANSITIONS, "cycle count", code)
    db.execute("UPDATE cycle_counts SET status = 'cancelled' WHERE id = ?", (count["id"],))
    db.audit(actor, "cycle_count.cancel", "cycle_count", int(count["id"]), {"code": code})
    return get_count(db, code)


def variance_report(db: Database, code: str) -> dict[str, object]:
    lines = count_lines(db, code)
    counted = [line for line in lines if line["counted_quantity"] is not None]
    system_total = sum(int(line["system_quantity"]) for line in counted)
    variance_pieces = sum(int(line["variance"] or 0) for line in counted)
    return {
        "count_code": code,
        "lines": len(lines),
        "counted_lines": len(counted),
        "exact_lines": sum(1 for line in counted if int(line["variance"] or 0) == 0),
        "variance_pieces": variance_pieces,
        "variance_value_cents": sum(int(line["variance_value_cents"] or 0) for line in counted),
        "accuracy_percent": (
            round(100 * (1 - abs(variance_pieces) / system_total), 2) if system_total else 100.0
        ),
    }
