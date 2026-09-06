"""Extended producer responsibility: obligations, fees, settlement.

An EPR obligation is one market, one product category and one
explicit period, carrying the fee rate in integer cents per
kilogram and the recycled share that eco-modulates it: the higher
the recycled content placed on that market, the deeper the fee
discount, derived from fixed tiers at creation and stored so later
tier changes never rewrite history.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.circular_common import (
    CHILD_TABLES,
    category,
    discount_bps_for,
    fee_cents_for,
    party_code,
    require_bps,
    require_cents,
    require_grams,
    require_period,
)
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    insert_child,
    require_second_person,
    row_by_id,
    stamp,
)

EPR_STATUSES = ("open", "accrued", "settled")
MAX_RATE_CENTS_PER_KG = 10000
MAX_PLACED_GRAMS = 10**9
_EPR_SELECT = "SELECT x.* FROM circular_epr_obligations x"


@mutation
def add_obligation(
    db: Database,
    actor: str,
    code: str,
    market_code: str,
    category_name: str,
    period_start_on: str,
    period_end_on: str,
    rate_cents_per_kg: int,
    recycled_share_bps: int = 0,
) -> Row:
    code = v.require_code(code, "obligation code")
    market = party_code(market_code, "market code")
    kind = category(category_name)
    start, end = require_period(period_start_on, period_end_on)
    rate = v.require_int(
        require_cents(rate_cents_per_kg, "rate cents per kg", 1),
        "rate cents per kg",
        1,
        MAX_RATE_CENTS_PER_KG,
    )
    share = require_bps(recycled_share_bps, "recycled share bps")
    existing = db.query_one(
        "SELECT code FROM circular_epr_obligations"
        " WHERE market_code = ? AND category = ?"
        " AND period_start_on = ? AND period_end_on = ?",
        (market, kind, start.isoformat(), end.isoformat()),
    )
    if existing:
        raise ConflictError(
            f"obligation {existing['code']} already covers {market} {kind}"
            f" {start} to {end}; accrue against it instead of duplicating the duty"
        )
    create_coded(
        db,
        actor,
        "circular_epr_obligations",
        "circular_epr_obligation",
        "EPR obligation",
        {
            "code": code,
            "market_code": market,
            "category": kind,
            "period_start_on": start.isoformat(),
            "period_end_on": end.isoformat(),
            "rate_cents_per_kg": rate,
            "recycled_share_bps": share,
            "discount_bps": discount_bps_for(share),
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "market_code": market, "category": kind},
    )
    return obligation_detail(db, code)


def get_obligation(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _EPR_SELECT, code, "EPR obligation")


def placements_of(db: Database, obligation_id: int) -> list[Row]:
    """Placement rows in date order."""
    return db.query(
        "SELECT placed_on, grams, reference, recorded_by"
        " FROM circular_epr_placements WHERE obligation_id = ?"
        " ORDER BY placed_on, reference",
        (obligation_id,),
    )


def obligation_detail(db: Database, code: str) -> Row:
    """One obligation with placements and outstanding fee."""
    obligation = get_obligation(db, code)
    obligation["placements"] = placements_of(db, int(obligation["id"]))
    obligation["outstanding_cents"] = int(obligation["fee_cents"]) - int(obligation["paid_cents"])
    return obligation


@mutation
def add_placement(
    db: Database,
    actor: str,
    obligation_code: str,
    placed_on: str,
    grams: int,
    reference: str,
) -> Row:
    """Record placed-on-market grams and re-accrue the exact fee.

    The fee is recomputed from the new placed total with a single
    rounding, never incremented by a separately rounded slice.
    """
    obligation = get_obligation(db, obligation_code)
    if obligation["status"] != "open":
        raise StateError(
            f"obligation {obligation_code} is {obligation['status']};"
            " placements land only while open"
        )
    day = v.parse_date(placed_on, "placed on")
    if (
        not str(obligation["period_start_on"])
        <= day.isoformat()
        <= str(obligation["period_end_on"])
    ):
        raise ValidationError(
            f"placed on {day} falls outside obligation period"
            f" {obligation['period_start_on']} to {obligation['period_end_on']}"
        )
    amount = require_grams(grams, "placed grams", 1)
    ref = v.require_text(reference, "placement reference")
    existing = db.query_one(
        "SELECT id FROM circular_epr_placements WHERE obligation_id = ? AND reference = ?",
        (obligation["id"], ref),
    )
    if existing:
        raise ConflictError(f"obligation {obligation_code} already records placement {ref}")
    placed_total = int(obligation["placed_grams"]) + amount
    if placed_total > MAX_PLACED_GRAMS:
        raise ValidationError(
            f"obligation {obligation_code} placed grams would pass"
            f" {MAX_PLACED_GRAMS}; split the duty by period instead"
        )
    row_id = insert_child(
        db,
        "circular_epr_placements",
        {
            "obligation_id": obligation["id"],
            "placed_on": day.isoformat(),
            "grams": amount,
            "reference": ref,
            "recorded_by": actor,
            "created_at": stamp(),
        },
        CHILD_TABLES,
    )
    fee = fee_cents_for(
        placed_total,
        int(obligation["rate_cents_per_kg"]),
        int(obligation["discount_bps"]),
    )
    db.execute(
        "UPDATE circular_epr_obligations SET placed_grams = ?, fee_cents = ? WHERE id = ?",
        (placed_total, fee, obligation["id"]),
    )
    audit_row(
        db,
        actor,
        "circular_epr_obligation.placement",
        "circular_epr_obligation",
        int(obligation["id"]),
        {"code": obligation_code, "reference": ref, "grams": amount, "fee_cents": fee},
    )
    row = row_by_id(db, "circular_epr_placements", row_id)
    row["obligation_code"] = obligation_code
    row["placed_grams"] = placed_total
    row["fee_cents"] = fee
    return row


@mutation
def accrue_obligation(db: Database, actor: str, code: str, on: str) -> Row:
    """Freeze an open obligation's fee for settlement."""
    obligation = get_obligation(db, code)
    if obligation["status"] != "open":
        raise StateError(f"obligation {code} is {obligation['status']}, not open")
    if int(obligation["placed_grams"]) <= 0:
        raise StateError(f"obligation {code} has no placements; nothing to accrue")
    day = v.parse_date(on, "accrued on")
    if day.isoformat() < str(obligation["period_start_on"]):
        raise ValidationError(
            f"accrued on must not be before period start ({obligation['period_start_on']})"
        )
    db.execute(
        "UPDATE circular_epr_obligations SET status = 'accrued',"
        " accrued_by = ?, accrued_on = ? WHERE id = ?",
        (actor, day.isoformat(), obligation["id"]),
    )
    audit_row(
        db,
        actor,
        "circular_epr_obligation.accrue",
        "circular_epr_obligation",
        int(obligation["id"]),
        {"code": code, "fee_cents": obligation["fee_cents"]},
    )
    return obligation_detail(db, code)


@mutation
def settle_obligation(
    db: Database,
    actor: str,
    code: str,
    on: str,
    paid_cents: int,
    settlement_ref: str,
) -> Row:
    """Settle an accrued obligation for exactly its fee, second person."""
    obligation = get_obligation(db, code)
    if obligation["status"] != "accrued":
        raise StateError(f"obligation {code} is {obligation['status']}, not accrued")
    require_second_person(actor, str(obligation["accrued_by"]), f"settling obligation {code}")
    day = v.parse_date(on, "settled on")
    if day.isoformat() < str(obligation["accrued_on"]):
        raise ValidationError(
            f"settled on must not be before accrued on ({obligation['accrued_on']})"
        )
    paid = require_cents(paid_cents, "paid cents", 1)
    if paid != int(obligation["fee_cents"]):
        raise ValidationError(
            f"paid cents {paid} do not equal the accrued fee"
            f" of {obligation['fee_cents']} cents; EPR settles exactly or not at all"
        )
    db.execute(
        "UPDATE circular_epr_obligations SET status = 'settled',"
        " settled_by = ?, settled_on = ?, settlement_ref = ?,"
        " paid_cents = ? WHERE id = ?",
        (
            actor,
            day.isoformat(),
            v.require_text(settlement_ref, "settlement reference"),
            paid,
            obligation["id"],
        ),
    )
    audit_row(
        db,
        actor,
        "circular_epr_obligation.settle",
        "circular_epr_obligation",
        int(obligation["id"]),
        {"code": code, "paid_cents": paid},
    )
    return obligation_detail(db, code)
