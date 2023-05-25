"""Sourcing digest: one-page answers across plans, rebates and stock.

Each report is a single grouped query (or a fold over one) so the
digest costs a fixed number of round trips however large the store
grows. Money stays integer cents; shares and yields are basis
points so no float ever reaches a stored or printed total.
"""

from __future__ import annotations

from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.errors import ValidationError


def _bps(part: int, whole: int) -> int:
    """Basis points of part/whole, 0 when there is nothing to share."""
    return round(10000 * part / whole) if whole else 0


def spend_concentration(db: Database, period_start: str, period_end: str) -> dict[str, Any]:
    """Supplier share of matched invoice spend and its concentration.

    The Herfindahl index (sum of squared shares, in basis points of
    the 0..10000 scale) names single-supplier dependence in one
    number: above 2500 the store is concentrated by the usual
    antitrust yardstick, which is exactly when a rebate contract or
    a second source stops being optional.
    """
    start = v.parse_date(period_start, "period start").isoformat()
    end = v.parse_date(period_end, "period end").isoformat()
    if end < start:
        raise ValidationError("period end must not be before period start")
    rows = db.query(
        "SELECT s.code AS supplier_code,"
        " SUM(i.amount_cents - i.tax_cents) AS spend_cents, COUNT(*) AS invoices"
        " FROM supplier_invoices i JOIN suppliers s ON s.id = i.supplier_id"
        " WHERE i.status IN ('matched', 'approved', 'paid')"
        " AND i.issued_on BETWEEN ? AND ?"
        " GROUP BY s.code ORDER BY spend_cents DESC, s.code",
        (start, end),
    )
    total = sum(int(row["spend_cents"] or 0) for row in rows)
    suppliers = [
        {
            "supplier_code": row["supplier_code"],
            "spend_cents": int(row["spend_cents"] or 0),
            "invoices": int(row["invoices"]),
            "share_bps": _bps(int(row["spend_cents"] or 0), total),
        }
        for row in rows
    ]
    herfindahl = sum(entry["share_bps"] ** 2 for entry in suppliers) // 10000
    return {
        "period_start": start,
        "period_end": end,
        "total_spend_cents": total,
        "supplier_count": len(suppliers),
        "herfindahl_bps": herfindahl,
        "concentrated": herfindahl > 2500,
        "suppliers": suppliers,
    }


def plan_conversion(db: Database) -> list[Row]:
    """Per-plan conversion: lines proposed, approved, converted, skipped.

    A plan whose approved lines never convert is a purchasing
    intention that died in a drawer; the unconverted value prices
    that drawer so it can be chased by amount, not by anecdote.
    """
    rows = db.query(
        "SELECT p.code AS plan_code, p.status AS plan_status, p.as_of,"
        " COUNT(l.id) AS lines,"
        " SUM(l.status = 'converted') AS converted_lines,"
        " SUM(l.status = 'approved') AS approved_lines,"
        " SUM(l.status = 'proposed') AS proposed_lines,"
        " COALESCE(SUM(CASE WHEN l.status = 'approved'"
        "   THEN l.estimated_cost_cents ELSE 0 END), 0) AS unconverted_cents,"
        " COALESCE(SUM(l.estimated_cost_cents), 0) AS estimated_cents"
        " FROM purchase_plans p LEFT JOIN purchase_plan_lines l ON l.plan_id = p.id"
        " GROUP BY p.code, p.status, p.as_of ORDER BY p.as_of, p.code"
    )
    return [
        {
            **dict(row),
            "conversion_bps": _bps(int(row["converted_lines"] or 0), int(row["lines"] or 0)),
        }
        for row in rows
    ]


def rebate_yield(db: Database) -> list[Row]:
    """Accrued and claimed rebate per supplier contract, with yield.

    Yield is accrued over the spend that earned it; a contract
    accruing well but claiming nothing shows up as a claim rate
    near zero, which is money left with the supplier.
    """
    rows = db.query(
        "SELECT c.code AS contract_code, s.code AS supplier_code, c.status,"
        " COALESCE(SUM(a.spend_cents), 0) AS spend_cents,"
        " COALESCE(SUM(a.accrued_cents), 0) AS accrued_cents,"
        " COALESCE((SELECT SUM(cl.amount_cents) FROM rebate_claims cl"
        "   JOIN rebate_accruals a2 ON a2.id = cl.accrual_id"
        "   WHERE a2.contract_id = c.id"
        "   AND cl.status IN ('submitted', 'settled')), 0) AS claimed_cents"
        " FROM supplier_contracts c JOIN suppliers s ON s.id = c.supplier_id"
        " LEFT JOIN rebate_accruals a ON a.contract_id = c.id"
        " GROUP BY c.code, s.code, c.status ORDER BY c.code"
    )
    return [
        {
            **dict(row),
            "yield_bps": _bps(int(row["accrued_cents"]), int(row["spend_cents"])),
            "claim_rate_bps": _bps(int(row["claimed_cents"]), int(row["accrued_cents"])),
            "unclaimed_cents": int(row["accrued_cents"]) - int(row["claimed_cents"]),
        }
        for row in rows
    ]


def consignment_exposure(db: Database, as_of: str) -> dict[str, Any]:
    """Held value and open payables by supplier, overdue split out."""
    on = v.parse_date(as_of, "as-of date").isoformat()
    rows = db.query(
        "SELECT s.code AS supplier_code, COUNT(DISTINCT ca.id) AS agreements,"
        " COALESCE(SUM(CAST(ca.held_quantity * ca.unit_price_millicents"
        "   AS INTEGER) / 1000), 0) AS held_value_cents"
        " FROM consignment_agreements ca JOIN suppliers s ON s.id = ca.supplier_id"
        " WHERE ca.status IN ('active', 'suspended')"
        " GROUP BY s.code ORDER BY s.code"
    )
    payables = db.query_one(
        "SELECT COALESCE(SUM(amount_cents), 0) AS open_cents,"
        " COALESCE(SUM(CASE WHEN due_on < ? THEN amount_cents ELSE 0 END), 0)"
        "   AS overdue_cents, COUNT(*) AS open_count"
        " FROM consignment_payables WHERE status = 'open'",
        (on,),
    )
    suppliers = [dict(row) for row in rows]
    return {
        "as_of": on,
        "held_value_cents": sum(int(row["held_value_cents"]) for row in suppliers),
        "open_payable_cents": int(payables["open_cents"]) if payables else 0,
        "overdue_payable_cents": int(payables["overdue_cents"]) if payables else 0,
        "open_payables": int(payables["open_count"]) if payables else 0,
        "suppliers": suppliers,
    }


def vmi_band_summary(db: Database) -> dict[str, Any]:
    """Active VMI agreements by band position, valued at catalogue price."""
    rows = db.query(
        "SELECT va.code, va.min_quantity, va.max_quantity,"
        " COALESCE((SELECT SUM(quantity) FROM consumable_balances b"
        "   WHERE b.consumable_id = va.consumable_id"
        "   AND (va.plant_id IS NULL OR b.plant_id = va.plant_id)), 0) AS on_hand,"
        " COALESCE((SELECT p.unit_price_cents FROM supplier_products p"
        "   WHERE p.supplier_id = va.supplier_id AND p.sku = va.sku), 0)"
        "   AS unit_price_cents,"
        " COALESCE((SELECT p.pack_quantity FROM supplier_products p"
        "   WHERE p.supplier_id = va.supplier_id AND p.sku = va.sku), 1)"
        "   AS pack_quantity"
        " FROM vmi_agreements va WHERE va.status = 'active' ORDER BY va.code"
    )
    bands: dict[str, dict[str, int]] = {
        name: {"agreements": 0, "on_hand": 0, "value_cents": 0}
        for name in ("below_min", "in_band", "above_max")
    }
    for row in rows:
        on_hand = int(row["on_hand"])
        if on_hand < int(row["min_quantity"]):
            band = bands["below_min"]
        elif on_hand > int(row["max_quantity"]):
            band = bands["above_max"]
        else:
            band = bands["in_band"]
        band["agreements"] += 1
        band["on_hand"] += on_hand
        pack = int(row["pack_quantity"]) or 1
        band["value_cents"] += on_hand * int(row["unit_price_cents"]) // pack
    return {"active_agreements": len(rows), "bands": bands}


def spares_coverage(db: Database) -> dict[str, Any]:
    """Criticality coverage: profiled spares by VED class and band state."""
    rows = db.query(
        "SELECT sp.criticality, COUNT(*) AS profiles,"
        " SUM(sp.max_quantity > sp.min_quantity) AS banded,"
        " SUM(sp.min_quantity = 0 AND sp.max_quantity = 0) AS unbanded"
        " FROM spare_profiles sp GROUP BY sp.criticality ORDER BY sp.criticality"
    )
    unprofiled = db.query_one(
        "SELECT COUNT(*) AS n FROM consumables c"
        " LEFT JOIN spare_profiles sp ON sp.consumable_id = c.id"
        " WHERE c.category = 'spare_part' AND c.status = 'active' AND sp.id IS NULL"
    )
    by_class = {str(row["criticality"]): dict(row) for row in rows}
    return {
        "profiled": sum(int(row["profiles"]) for row in rows),
        "unprofiled": int(unprofiled["n"]) if unprofiled else 0,
        "by_criticality": by_class,
    }


def sourcing_digest(db: Database, as_of: str) -> dict[str, Any]:
    """The whole sourcing picture on one page, as of a stated date."""
    on = v.parse_date(as_of, "as-of date")
    year_start = on.replace(month=1, day=1).isoformat()
    plans = plan_conversion(db)
    yields = rebate_yield(db)
    return {
        "as_of": on.isoformat(),
        "spend_concentration": spend_concentration(db, year_start, on.isoformat()),
        "plans": {
            "total": len(plans),
            "unconverted_cents": sum(int(row["unconverted_cents"]) for row in plans),
        },
        "rebates": {
            "contracts": len(yields),
            "accrued_cents": sum(int(row["accrued_cents"]) for row in yields),
            "unclaimed_cents": sum(int(row["unclaimed_cents"]) for row in yields),
        },
        "consignment": consignment_exposure(db, on.isoformat()),
        "vmi": vmi_band_summary(db),
        "spares": spares_coverage(db),
    }
