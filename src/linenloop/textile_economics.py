"""Repair-versus-replace economics on remaining wash life.

The naive comparison -- repair cost against replacement price --
always favours repair, because it ignores that the repaired piece is
old. Here both options are priced over the same horizon, the washes
the piece has left: repair costs its bench bill now, replacement
costs the new piece minus the discounted residual value of the life
beyond the horizon. Within five percent of replacement value the
answer is honestly ``marginal``; the bench, not the spreadsheet,
should decide those.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import NotFoundError, StateError, ValidationError
from linenloop.items import get_item
from linenloop.records import ensure_new_code, fetch_by_code, list_coded
from linenloop.repairs import get_repair_order, list_repair_lines
from linenloop.textile_economics_reports import (
    assess_values,
    assessment_summary,
    fleet_economics,
    repair_history_by_month,
    replacement_wave,
    sensitivity,
)
from linenloop.textile_economics_reports import expected_life as _expected_life

__all__ = [
    "RECOMMENDATIONS",
    "assess_repair",
    "assess_values",
    "assessment_summary",
    "break_even_repair_cents",
    "fleet_economics",
    "get_assessment",
    "list_assessments",
    "repair_history_by_month",
    "replacement_wave",
    "sensitivity",
]

RECOMMENDATIONS = ("repair", "marginal", "replace")


def break_even_repair_cents(
    replacement_cents: int,
    age_washes: int,
    expected_life_washes: int,
    discount_bps: int = 800,
    washes_per_year: int = 52,
) -> Row:
    """The most a repair may cost before replacement wins outright."""
    values = assess_values(
        0, replacement_cents, age_washes, expected_life_washes, discount_bps, washes_per_year
    )
    return {
        "break_even_cents": values["npv_replace_cents"],
        "remaining_washes": values["remaining_washes"],
        "replacement_per_wash_cents": values["replacement_per_wash_cents"],
    }


@mutation
def assess_repair(
    db: Database,
    actor: str,
    code: str,
    item_code: str | None = None,
    repair_cost_cents: int | None = None,
    age_washes: int | None = None,
    expected_life_washes: int | None = None,
    replacement_cents: int | None = None,
    piece_tag: str | None = None,
    repair_order_code: str | None = None,
    discount_bps: int = 800,
    washes_per_year: int = 52,
    on: str | None = None,
) -> Row:
    """Record an assessment, deriving inputs from piece/repair records.

    A piece tag supplies item and wash age; a repair order supplies
    the observed unit repair cost for the item. Explicit arguments
    always win over derived ones, and the stored row keeps the inputs
    so the recommendation can be re-derived.
    """
    code = v.require_code(code, "assessment code")
    ensure_new_code(db, "textile_repair_assessments", code, "repair assessment")
    assessed_on = v.parse_date(on, "assessed on") if on else date.today()
    piece_id: int | None = None
    if piece_tag:
        piece = db.query_one(
            "SELECT p.*, i.code AS item_code FROM pieces p"
            " JOIN items i ON i.id = p.item_id WHERE p.tag = ?",
            (piece_tag,),
        )
        if piece is None:
            raise NotFoundError(f"no such piece: {piece_tag}")
        piece_id = int(piece["id"])
        item_code = item_code or str(piece["item_code"])
        if age_washes is None:
            age_washes = int(piece["wash_count"])
    if not item_code:
        raise ValidationError("an assessment needs an item or a piece tag")
    item = get_item(db, item_code)
    order_id: int | None = None
    if repair_order_code:
        order = get_repair_order(db, repair_order_code)
        order_id = int(order["id"])
        if repair_cost_cents is None:
            lines = [
                line
                for line in list_repair_lines(db, repair_order_code)
                if line["item_code"] == item_code
            ]
            if not lines or lines[0]["unit_repair_cents"] is None:
                raise StateError(
                    f"repair order {repair_order_code} has no repaired {item_code}"
                    " line to price from"
                )
            repair_cost_cents = int(lines[0]["unit_repair_cents"])
    if repair_cost_cents is None:
        raise ValidationError("an assessment needs a repair cost or a repair order")
    if age_washes is None:
        raise ValidationError("an assessment needs an age in washes or a piece tag")
    life = _expected_life(db, item_code, expected_life_washes, assessed_on.isoformat())
    replacement = (
        replacement_cents if replacement_cents is not None else int(item["replacement_cents"])
    )
    values = assess_values(
        repair_cost_cents, replacement, age_washes, life, discount_bps, washes_per_year
    )
    cursor = db.execute(
        "INSERT INTO textile_repair_assessments (code, item_id, piece_id, repair_order_id,"
        " age_washes, expected_life_washes, remaining_washes, repair_cost_cents,"
        " replacement_cents, discount_bps, washes_per_year, npv_repair_cents,"
        " npv_replace_cents, saving_cents, recommendation, assessed_on, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            item["id"],
            piece_id,
            order_id,
            age_washes,
            life,
            values["remaining_washes"],
            repair_cost_cents,
            replacement,
            discount_bps,
            washes_per_year,
            values["npv_repair_cents"],
            values["npv_replace_cents"],
            values["saving_cents"],
            values["recommendation"],
            assessed_on.isoformat(),
            actor,
            utc_now(),
        ),
    )
    assessment_id = int(cursor.lastrowid or 0)
    db.audit(
        actor,
        "textile.assess",
        "textile_assessment",
        assessment_id,
        {"code": code, "recommendation": values["recommendation"]},
    )
    return get_assessment(db, code)


def get_assessment(db: Database, code: str) -> Row:
    row = fetch_by_code(
        db,
        "SELECT a.*, i.code AS item_code, p.tag AS piece_tag, o.code AS repair_order_code"
        " FROM textile_repair_assessments a JOIN items i ON i.id = a.item_id"
        " LEFT JOIN pieces p ON p.id = a.piece_id"
        " LEFT JOIN repair_orders o ON o.id = a.repair_order_id WHERE a.code = ?",
        code,
        "repair assessment",
        "assessment code",
    )
    values = assess_values(
        int(row["repair_cost_cents"]),
        int(row["replacement_cents"]),
        int(row["age_washes"]),
        int(row["expected_life_washes"]),
        int(row["discount_bps"]),
        int(row["washes_per_year"]),
    )
    row.update(
        {
            key: values[key]
            for key in ("repair_per_wash_cents", "replacement_per_wash_cents", "life_used_bps")
        }
    )
    return row


def list_assessments(
    db: Database,
    item_code: str | None = None,
    recommendation: str | None = None,
    limit: int = 500,
) -> list[Row]:
    recommendation = v.check_listing(limit, recommendation, RECOMMENDATIONS)
    item_id = int(get_item(db, item_code)["id"]) if item_code else None
    return list_coded(
        db,
        "textile_repair_assessments",
        limit,
        ("item_id", item_id),
        ("recommendation", recommendation),
    )
