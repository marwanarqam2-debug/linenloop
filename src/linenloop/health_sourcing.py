"""Doctor checks for sourcing: plans, rebates, consignment, VMI, spares.

Failures are broken invariants (held stock disagreeing with its
ledger, a claim exceeding its accrual, a converted line with no
order); warnings are states an operator should clear (overdue
order-by dates, stock below a VMI minimum, unprofiled spare parts).
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import count_check


def sourcing_health_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    if "purchase_plans" not in table_set:
        return checks
    count_check(
        db,
        checks,
        "plan_lines_converted_without_order",
        "SELECT COUNT(*) AS n FROM purchase_plan_lines"
        " WHERE status = 'converted' AND purchase_order_id IS NULL",
        "every converted plan line names its purchase order",
        "{n} converted plan line(s) without a purchase order",
    )
    count_check(
        db,
        checks,
        "plan_lines_order_by_overdue",
        "SELECT COUNT(*) AS n FROM purchase_plan_lines"
        " WHERE status = 'approved' AND order_by_on < date('now')",
        "no approved plan line is past its order-by date",
        "{n} approved plan line(s) past their order-by date",
        status="warn",
    )
    if "rebate_claims" in table_set:
        count_check(
            db,
            checks,
            "rebate_claims_exceed_accrual",
            "SELECT COUNT(*) AS n FROM rebate_accruals a WHERE"
            " (SELECT COALESCE(SUM(amount_cents), 0) FROM rebate_claims c"
            "  WHERE c.accrual_id = a.id"
            "  AND c.status IN ('draft', 'submitted', 'settled')) > a.accrued_cents",
            "no rebate accrual is claimed beyond what accrued",
            "{n} rebate accrual(s) claimed beyond what accrued",
        )
        count_check(
            db,
            checks,
            "rebate_contracts_expiring",
            "SELECT COUNT(*) AS n FROM supplier_contracts"
            " WHERE status = 'active' AND ends_on < date('now', '+30 days')",
            "no active supplier contract expires within 30 days",
            "{n} active supplier contract(s) expire within 30 days or already have",
            status="warn",
        )
    if "consignment_agreements" in table_set:
        count_check(
            db,
            checks,
            "consignment_held_drift",
            "SELECT COUNT(*) AS n FROM consignment_agreements ca WHERE"
            " ca.held_quantity != COALESCE((SELECT SUM(quantity)"
            "  FROM consignment_movements m WHERE m.agreement_id = ca.id), 0)",
            "consignment held quantities agree with their movement ledgers",
            "{n} consignment agreement(s) whose held quantity drifts from its ledger",
        )
        count_check(
            db,
            checks,
            "consignment_held_negative",
            "SELECT COUNT(*) AS n FROM consignment_agreements WHERE held_quantity < 0",
            "no consignment agreement holds a negative quantity",
            "{n} consignment agreement(s) hold a negative quantity",
        )
        count_check(
            db,
            checks,
            "consignment_payables_overdue",
            "SELECT COUNT(*) AS n FROM consignment_payables"
            " WHERE status = 'open' AND due_on < date('now')",
            "no consignment payable is overdue",
            "{n} consignment payable(s) overdue",
            status="warn",
        )
    if "vmi_agreements" in table_set:
        count_check(
            db,
            checks,
            "vmi_below_min",
            "SELECT COUNT(*) AS n FROM vmi_agreements va"
            " WHERE va.status = 'active' AND COALESCE((SELECT SUM(quantity)"
            "  FROM consumable_balances b WHERE b.consumable_id = va.consumable_id"
            "  AND (va.plant_id IS NULL OR b.plant_id = va.plant_id)), 0)"
            "  < va.min_quantity",
            "every active VMI agreement holds at least its minimum",
            "{n} active VMI agreement(s) below their minimum quantity",
            status="warn",
        )
        count_check(
            db,
            checks,
            "vmi_proposals_converted_without_order",
            "SELECT COUNT(*) AS n FROM vmi_proposals"
            " WHERE status = 'converted' AND purchase_order_id IS NULL",
            "every converted VMI proposal names its purchase order",
            "{n} converted VMI proposal(s) without a purchase order",
        )
    if "spare_profiles" in table_set:
        count_check(
            db,
            checks,
            "spare_parts_unprofiled",
            "SELECT COUNT(*) AS n FROM consumables c"
            " LEFT JOIN spare_profiles sp ON sp.consumable_id = c.id"
            " WHERE c.category = 'spare_part' AND c.status = 'active' AND sp.id IS NULL",
            "every spare part has a criticality profile",
            "{n} spare part(s) without a criticality profile",
            status="warn",
        )
        count_check(
            db,
            checks,
            "spare_bands_inverted",
            "SELECT COUNT(*) AS n FROM spare_profiles WHERE max_quantity < min_quantity",
            "no spare min/max band is inverted",
            "{n} spare profile(s) with max below min",
        )
    return checks
