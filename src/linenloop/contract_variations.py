"""Contract variation orders: dated, approved scope and price changes.

A variation is the controlled way a live contract changes: par levels,
line prices, minimum charge or end date move only through an order
that was requested by one person, approved by another, and applied on
or after its effective date. Lines snapshot old and new par and price
at the moment they are added, so the knock-on -- pieces of par gained
or lost, rental value per delivery cycle, minimum-charge movement --
is previewable before approval and identical after application.
Applying writes through to ``contract_lines`` and ``contracts`` using
the same rules as direct editing (par zero removes the line, an ended
contract refuses), and marks the order applied exactly once.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.contracts import get_contract, list_contract_lines
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError
from linenloop.items import get_item
from linenloop.records import check_transition, list_coded
from linenloop.tenders_common import fetch_coded, new_coded, require_distinct_person

KINDS = ("scope", "price", "par", "minimum_charge", "term", "mixed")
STATUSES = ("draft", "pending", "approved", "rejected", "applied", "cancelled")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("pending", "cancelled"),
    "pending": ("approved", "rejected", "cancelled"),
    "approved": ("applied", "cancelled"),
    "rejected": (),
    "applied": (),
    "cancelled": (),
}
_SELECT = (
    "SELECT x.*, c.code AS contract_code, cu.code AS customer_code"
    " FROM contract_variations x JOIN contracts c ON c.id = x.contract_id"
    " JOIN customers cu ON cu.id = c.customer_id WHERE x.code = ?"
)


@mutation
def create_variation(
    db: Database,
    actor: str,
    code: str,
    contract_code: str,
    title: str,
    effective_from: str,
    kind: str = "mixed",
    description: str = "",
    monthly_delta_cents: int = 0,
    one_off_cents: int = 0,
    new_minimum_charge_cents: int | None = None,
    new_ends_on: str | None = None,
) -> Row:
    code = new_coded(db, "contract_variations", code, "contract variation", "variation code")
    contract = get_contract(db, contract_code)
    if contract["status"] == "ended":
        raise StateError(f"contract {contract_code} has ended; variations need a live contract")
    if new_minimum_charge_cents is not None:
        v.require_int(new_minimum_charge_cents, "new minimum charge", minimum=0)
    ends = v.parse_date(new_ends_on, "new end date") if new_ends_on else None
    if ends and ends.isoformat() < str(contract["starts_on"]):
        raise StateError("new end date must not be before the contract start")
    cursor = db.execute(
        "INSERT INTO contract_variations (code, contract_id, kind, title, description,"
        " effective_from, monthly_delta_cents, one_off_cents, new_minimum_charge_cents,"
        " new_ends_on, requested_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            contract["id"],
            v.require_choice(kind, KINDS, "variation kind"),
            v.require_text(title, "title"),
            v.optional_text(description, "description", 1000),
            v.parse_date(effective_from, "effective from").isoformat(),
            monthly_delta_cents,
            one_off_cents,
            new_minimum_charge_cents,
            ends.isoformat() if ends else None,
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "variation.create",
        "contract_variation",
        int(cursor.lastrowid or 0),
        {"code": code, "contract": contract_code},
    )
    return get_variation(db, code)


def get_variation(db: Database, code: str) -> Row:
    return fetch_coded(db, _SELECT, code, "contract variation", "variation code")


def list_variations(
    db: Database, contract_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    if status is not None:
        status = v.require_choice(status, STATUSES, "status")
    if contract_code is None:
        return list_coded(db, "contract_variations", limit, ("status", status))
    contract = get_contract(db, contract_code)
    v.require_int(limit, "limit", 1, 10000)
    return db.query(
        "SELECT x.*, c.code AS contract_code FROM contract_variations x"
        " JOIN contracts c ON c.id = x.contract_id WHERE x.contract_id = ?"
        " AND (? IS NULL OR x.status = ?) ORDER BY x.effective_from, x.code LIMIT ?",
        (contract["id"], status, status, limit),
    )


def _require_draft(variation: Row) -> None:
    if variation["status"] != "draft":
        raise StateError(
            f"variation {variation['code']} is {variation['status']}; lines change while draft"
        )


@mutation
def add_variation_line(
    db: Database,
    actor: str,
    code: str,
    item_code: str,
    new_par_level: int,
    new_rental_cents: int | None = None,
) -> Row:
    """Add a par/price line, snapshotting the contract's current values."""
    variation = get_variation(db, code)
    _require_draft(variation)
    v.require_int(new_par_level, "new par level", 0, 1000000)
    if new_rental_cents is not None:
        v.require_int(new_rental_cents, "new rental price", minimum=0)
    item = get_item(db, item_code)
    if item["status"] == "retired" and new_par_level > 0:
        raise StateError(f"item {item_code} is retired")
    current = db.query_one(
        "SELECT par_level, rental_cents FROM contract_lines WHERE contract_id = ? AND item_id = ?",
        (variation["contract_id"], item["id"]),
    )
    old_par = int(current["par_level"]) if current else 0
    old_rental = current["rental_cents"] if current else None
    if new_par_level == old_par and new_rental_cents == old_rental:
        raise StateError(f"variation line for {item_code} changes nothing")
    db.execute(
        "INSERT INTO contract_variation_lines (variation_id, item_id, old_par_level,"
        " new_par_level, old_rental_cents, new_rental_cents) VALUES (?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(variation_id, item_id) DO UPDATE SET"
        " new_par_level = excluded.new_par_level,"
        " new_rental_cents = excluded.new_rental_cents",
        (variation["id"], item["id"], old_par, new_par_level, old_rental, new_rental_cents),
    )
    db.audit(
        actor,
        "variation.line",
        "contract_variation",
        int(variation["id"]),
        {"code": code, "item": item_code, "old_par": old_par, "new_par": new_par_level},
    )
    return variation_preview(db, code)


@mutation
def remove_variation_line(db: Database, actor: str, code: str, item_code: str) -> Row:
    variation = get_variation(db, code)
    _require_draft(variation)
    item = get_item(db, item_code)
    cursor = db.execute(
        "DELETE FROM contract_variation_lines WHERE variation_id = ? AND item_id = ?",
        (variation["id"], item["id"]),
    )
    if cursor.rowcount == 0:
        raise NotFoundError(f"variation {code} has no line for {item_code}")
    db.audit(
        actor,
        "variation.line_remove",
        "contract_variation",
        int(variation["id"]),
        {"code": code, "item": item_code},
    )
    return variation_preview(db, code)


def list_variation_lines(db: Database, code: str) -> list[Row]:
    variation = get_variation(db, code)
    return db.query(
        "SELECT i.code AS item_code, i.name AS item_name, x.old_par_level, x.new_par_level,"
        " x.old_rental_cents, x.new_rental_cents,"
        " COALESCE(x.old_rental_cents, i.rental_cents) AS old_effective_cents,"
        " COALESCE(x.new_rental_cents, i.rental_cents) AS new_effective_cents"
        " FROM contract_variation_lines x JOIN items i ON i.id = x.item_id"
        " WHERE x.variation_id = ? ORDER BY i.code",
        (variation["id"],),
    )


def variation_preview(db: Database, code: str) -> Row:
    """Knock-on before anyone approves: par, cycle value, billing terms."""
    variation = get_variation(db, code)
    contract = get_contract(db, str(variation["contract_code"]))
    lines = list_variation_lines(db, code)
    par_delta = sum(int(line["new_par_level"]) - int(line["old_par_level"]) for line in lines)
    cycle_delta = sum(
        int(line["new_par_level"]) * int(line["new_effective_cents"])
        - int(line["old_par_level"]) * int(line["old_effective_cents"])
        for line in lines
    )
    current_par = sum(
        int(line["par_level"]) for line in list_contract_lines(db, str(variation["contract_code"]))
    )
    return {
        **variation,
        "lines": lines,
        "par_delta": par_delta,
        "current_par_total": current_par,
        "new_par_total": current_par + par_delta,
        "cycle_value_delta_cents": cycle_delta,
        "minimum_charge_delta_cents": (
            int(variation["new_minimum_charge_cents"]) - int(contract["minimum_charge_cents"])
            if variation["new_minimum_charge_cents"] is not None
            else 0
        ),
        "first_year_delta_cents": int(variation["monthly_delta_cents"]) * 12
        + int(variation["one_off_cents"]),
    }


@mutation
def set_variation_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Submit, approve, reject or cancel; approval is a second person."""
    status = v.require_choice(status, STATUSES, "status")
    variation = get_variation(db, code)
    if status == "applied":
        raise StateError("use apply_variation so the contract actually changes")
    check_transition(str(variation["status"]), status, _TRANSITIONS, "variation", code)
    if status == "pending":
        preview = variation_preview(db, code)
        if (
            not preview["lines"]
            and variation["new_minimum_charge_cents"] is None
            and not variation["new_ends_on"]
            and not variation["monthly_delta_cents"]
            and not variation["one_off_cents"]
        ):
            raise StateError(f"variation {code} changes nothing; add a line or a term first")
    if status in ("approved", "rejected"):
        require_distinct_person(actor, str(variation["requested_by"]), f"variation {code} decision")
    db.execute(
        "UPDATE contract_variations SET status = ?, approved_by = ? WHERE id = ?",
        (status, actor if status == "approved" else variation["approved_by"], variation["id"]),
    )
    db.audit(
        actor,
        "variation.status",
        "contract_variation",
        int(variation["id"]),
        {"code": code, "from": variation["status"], "to": status},
    )
    return get_variation(db, code)


@mutation
def apply_variation(db: Database, actor: str, code: str, as_of: str | None = None) -> Row:
    """Apply an approved variation on or after its effective date."""
    variation = get_variation(db, code)
    if variation["status"] != "approved":
        raise StateError(f"variation {code} is {variation['status']}; only approved apply")
    today = v.parse_date(as_of, "as of") if as_of else date.today()
    if today.isoformat() < str(variation["effective_from"]):
        raise StateError(
            f"variation {code} is effective {variation['effective_from']};"
            f" it cannot apply on {today.isoformat()}"
        )
    contract = get_contract(db, str(variation["contract_code"]))
    if contract["status"] == "ended":
        raise StateError(f"contract {variation['contract_code']} has ended")
    preview = variation_preview(db, code)
    for line in preview["lines"]:
        item = get_item(db, str(line["item_code"]))
        if int(line["new_par_level"]) == 0:
            db.execute(
                "DELETE FROM contract_lines WHERE contract_id = ? AND item_id = ?",
                (contract["id"], item["id"]),
            )
        else:
            db.execute(
                "INSERT INTO contract_lines (contract_id, item_id, par_level, rental_cents)"
                " VALUES (?, ?, ?, ?) ON CONFLICT(contract_id, item_id) DO UPDATE SET"
                " par_level = excluded.par_level, rental_cents = excluded.rental_cents",
                (contract["id"], item["id"], line["new_par_level"], line["new_rental_cents"]),
            )
    if variation["new_minimum_charge_cents"] is not None:
        db.execute(
            "UPDATE contracts SET minimum_charge_cents = ? WHERE id = ?",
            (variation["new_minimum_charge_cents"], contract["id"]),
        )
    if variation["new_ends_on"]:
        db.execute(
            "UPDATE contracts SET ends_on = ? WHERE id = ?",
            (variation["new_ends_on"], contract["id"]),
        )
    db.execute(
        "UPDATE contract_variations SET status = 'applied', applied_on = ? WHERE id = ?",
        (today.isoformat(), variation["id"]),
    )
    db.audit(
        actor,
        "variation.apply",
        "contract",
        int(contract["id"]),
        {
            "code": code,
            "par_delta": preview["par_delta"],
            "cycle_value_delta_cents": preview["cycle_value_delta_cents"],
        },
    )
    return {**variation_preview(db, code), "status": "applied", "applied_on": today.isoformat()}


def due_variations(db: Database, as_of: str | None = None) -> list[Row]:
    """Approved variations whose effective date has arrived."""
    today = v.parse_date(as_of, "as of") if as_of else date.today()
    return db.query(
        "SELECT x.code, c.code AS contract_code, x.title, x.effective_from,"
        " x.monthly_delta_cents FROM contract_variations x"
        " JOIN contracts c ON c.id = x.contract_id"
        " WHERE x.status = 'approved' AND x.effective_from <= ?"
        " ORDER BY x.effective_from, x.code",
        (today.isoformat(),),
    )


def variation_history(db: Database, contract_code: str) -> Row:
    """Applied variation totals for one contract: the change ledger."""
    contract = get_contract(db, contract_code)
    rows = list_variations(db, contract_code, limit=10000)
    applied = [row for row in rows if row["status"] == "applied"]
    if contract["code"] != contract_code:  # pragma: no cover - get_contract guards
        raise ConflictError("contract mismatch")
    return {
        "contract_code": contract_code,
        "variations": len(rows),
        "applied": len(applied),
        "applied_monthly_delta_cents": sum(int(r["monthly_delta_cents"]) for r in applied),
        "applied_one_off_cents": sum(int(r["one_off_cents"]) for r in applied),
        "pending": sum(1 for r in rows if r["status"] in ("draft", "pending", "approved")),
    }


def variation_summary(db: Database) -> Row:
    """Variation pipeline by status with monthly value at stake."""
    rows = db.query(
        "SELECT status, COUNT(*) AS n, COALESCE(SUM(monthly_delta_cents), 0) AS monthly"
        " FROM contract_variations GROUP BY status ORDER BY status"
    )
    return {
        "by_status": rows,
        "open_monthly_delta_cents": sum(
            int(row["monthly"]) for row in rows if row["status"] in ("draft", "pending", "approved")
        ),
        "applied_monthly_delta_cents": sum(
            int(row["monthly"]) for row in rows if row["status"] == "applied"
        ),
    }
