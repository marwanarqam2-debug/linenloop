"""Applying contract variations, and the change ledger they leave.

Split from :mod:`linenloop.contract_variations` (drafting, lines,
preview, approval) at the seam between deciding a change and
writing it through: applying an approved order on or after its
effective date, the due list, and per-contract and pipeline
totals. Application writes through to ``contract_lines`` and
``contracts`` under the same rules as direct editing and marks
the order applied exactly once.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.contract_variations import (
    get_variation,
    list_variations,
    variation_preview,
)
from linenloop.contracts import get_contract
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.items import get_item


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
