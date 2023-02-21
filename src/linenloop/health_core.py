"""Core doctor checks: integrity-adjacent invariants of the base schema.

The area siblings (``health_access``, ``health_logistics``, ...) own
their subsystems' checks; what remains here is the original core --
foreign keys, stock and invoice arithmetic, transfer and repair
accounting, payment allocation, and the count-check tail for the
smaller core tables. Each check is skipped when its table is absent
so a partially migrated database still reports what it can.

Most core checks share one shape -- count the rows that break an
invariant, fail (or warn) when the count is non-zero -- so they are
declared as data in ``_COUNT_CHECKS`` and run by one loop. The two
checks that do not fit the shape (foreign keys, default plant) stay
as code; default plant runs in its historical position in the list.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import check as _check
from linenloop.health_common import count_check as _count_check

# (name, gate table, count query, ok detail, bad detail with {n}, status)
_COUNT_CHECKS: tuple[tuple[str, str, str, str, str, str], ...] = (
    (
        "stock_balances",
        "stock_balances",
        "SELECT COUNT(*) AS n FROM stock_balances WHERE quantity < 0",
        "no negative balances",
        "{n} negative balance(s)",
        "fail",
    ),
    (
        "invoice_totals",
        "invoices",
        "SELECT COUNT(*) AS n FROM invoices WHERE total_cents != subtotal_cents + tax_cents",
        "totals reconcile",
        "{n} invoice(s) do not add up",
        "fail",
    ),
    (
        "payments",
        "invoices",
        "SELECT COUNT(*) AS n FROM invoices inv"
        " WHERE (SELECT COALESCE(SUM(amount_cents), 0) FROM payments p"
        "        WHERE p.invoice_id = inv.id) > inv.total_cents",
        "no overpayments",
        "{n} overpaid invoice(s)",
        "fail",
    ),
    (
        "transfer_accounting",
        "transfers",
        "SELECT COUNT(*) AS n FROM transfer_lines"
        " WHERE received_quantity + damaged_quantity + lost_quantity"
        "   + returned_quantity > quantity",
        "transfer lines account within quantity",
        "{n} transfer line(s) over-accounted",
        "fail",
    ),
    (
        "repair_accounting",
        "repair_orders",
        "SELECT COUNT(*) AS n FROM repair_lines"
        " WHERE inspected_quantity > quantity"
        "   OR repairable_quantity + condemned_quantity + returned_quantity"
        "      != inspected_quantity"
        "   OR repaired_quantity > repairable_quantity",
        "repair outcomes reconcile",
        "{n} repair line(s) do not reconcile",
        "fail",
    ),
    (
        "open_downtime",
        "machines",
        "SELECT COUNT(*) AS n FROM maintenance_events WHERE ended_at IS NULL",
        "no open downtime",
        "{n} machine(s) still in downtime",
        "warn",
    ),
    (
        "payment_allocations",
        "payment_allocations",
        "SELECT COUNT(*) AS n FROM customer_payments cp"
        " WHERE (SELECT COALESCE(SUM(amount_cents), 0) FROM payment_allocations pa"
        "        WHERE pa.customer_payment_id = cp.id) > cp.amount_cents",
        "allocations within payments",
        "{n} payment(s) over-allocated",
        "fail",
    ),
    (
        "credit_notes",
        "credit_notes",
        "SELECT COUNT(*) AS n FROM invoices inv"
        " WHERE (SELECT COALESCE(SUM(amount_cents), 0) FROM credit_notes cn"
        "        WHERE cn.invoice_id = inv.id AND cn.status = 'issued')"
        "       + (SELECT COALESCE(SUM(amount_cents), 0) FROM payments p"
        "          WHERE p.invoice_id = inv.id) > inv.total_cents",
        "credits and payments within invoice totals",
        "{n} invoice(s) over-credited",
        "fail",
    ),
    (
        "error_events",
        "error_events",
        "SELECT COUNT(*) AS n FROM error_events WHERE status = 'open'",
        "no unresolved internal errors",
        "{n} unresolved internal error(s); see errors list",
        "warn",
    ),
    (
        "roster_overlaps",
        "roster_shifts",
        "SELECT COUNT(*) AS n FROM roster_shifts a JOIN roster_shifts b"
        " ON a.staff_id = b.staff_id AND a.id < b.id"
        " AND a.status IN ('planned', 'confirmed', 'completed')"
        " AND b.status IN ('planned', 'confirmed', 'completed')"
        " AND a.starts_at < b.ends_at AND b.starts_at < a.ends_at",
        "no overlapping roster shifts",
        "{n} overlapping roster shift pair(s)",
        "fail",
    ),
    (
        "inspection_accounting",
        "inspections",
        "SELECT COUNT(*) AS n FROM inspections i"
        " WHERE (SELECT COALESCE(SUM(quantity), 0) FROM inspection_defects x"
        "        WHERE x.inspection_id = i.id) > i.sample_size",
        "inspection defects within samples",
        "{n} inspection(s) record more defects than sampled",
        "fail",
    ),
    (
        "incident_actions",
        "incidents",
        "SELECT COUNT(*) AS n FROM incidents i WHERE i.status = 'closed'"
        " AND EXISTS (SELECT 1 FROM corrective_actions a"
        "   WHERE a.incident_id = i.id"
        "   AND a.status NOT IN ('verified', 'cancelled'))",
        "closed incidents have no open actions",
        "{n} closed incident(s) still have open actions",
        "fail",
    ),
    (
        "driver_licences",
        "staff",
        "SELECT COUNT(*) AS n FROM staff WHERE role = 'driver'"
        " AND status = 'active' AND licence_class = ''",
        "every active driver holds a licence class",
        "{n} active driver(s) without a licence class",
        "warn",
    ),
    (
        "purchase_order_receipts",
        "purchase_orders",
        "SELECT COUNT(*) AS n FROM purchase_order_lines WHERE received_quantity > quantity",
        "receipts within ordered quantities",
        "{n} order line(s) over-received",
        "fail",
    ),
    (
        "consumable_balances",
        "consumables",
        "SELECT COUNT(*) AS n FROM consumable_balances WHERE quantity < 0",
        "no negative consumable balances",
        "{n} negative consumable balance(s)",
        "fail",
    ),
    (
        "consumable_layers",
        "consumables",
        "SELECT COUNT(*) AS n FROM consumable_balances b"
        " WHERE b.quantity != COALESCE((SELECT SUM(l.quantity_remaining)"
        "   FROM stock_layers l WHERE l.consumable_id = b.consumable_id"
        "   AND l.plant_id = b.plant_id), 0)",
        "consumable balances reconcile to FIFO layers",
        "{n} consumable balance(s) differ from layer totals",
        "warn",
    ),
    (
        "supplier_payments",
        "supplier_invoices",
        "SELECT COUNT(*) AS n FROM supplier_invoices inv"
        " WHERE (SELECT COALESCE(SUM(amount_cents), 0) FROM supplier_payments pay"
        "        WHERE pay.supplier_invoice_id = inv.id) > inv.amount_cents",
        "supplier payments within invoice amounts",
        "{n} supplier invoice(s) overpaid",
        "fail",
    ),
    (
        "deposit_balances",
        "deposits",
        "SELECT COUNT(*) AS n FROM deposits d WHERE"
        " (SELECT COALESCE(SUM(amount_cents), 0) FROM deposit_applications a"
        "  WHERE a.deposit_id = d.id) > d.amount_cents",
        "deposits never overdrawn",
        "{n} deposit(s) overdrawn",
        "fail",
    ),
    (
        "statement_identity",
        "statements",
        "SELECT COUNT(*) AS n FROM statements WHERE closing_cents !="
        " opening_cents + invoiced_cents - paid_cents - credited_cents",
        "statement identities reconcile",
        "{n} statement(s) do not reconcile",
        "fail",
    ),
    (
        "claim_settlements",
        "claims",
        "SELECT COUNT(*) AS n FROM claims WHERE settled_cents > claimed_cents",
        "claim settlements within amounts claimed",
        "{n} claim(s) settled above claimed",
        "fail",
    ),
    (
        "tax_rate_overlaps",
        "tax_rates",
        "SELECT COUNT(*) AS n FROM tax_rates a JOIN tax_rates b"
        " ON a.jurisdiction_id = b.jurisdiction_id AND a.id < b.id"
        " AND a.effective_from <= COALESCE(b.effective_to, '9999-12-31')"
        " AND b.effective_from <= COALESCE(a.effective_to, '9999-12-31')",
        "tax rates never overlap",
        "{n} overlapping tax rate pair(s)",
        "fail",
    ),
    (
        "meter_readings",
        "meter_readings",
        "SELECT COUNT(*) AS n FROM meter_readings a JOIN meter_readings b"
        " ON a.meter_id = b.meter_id AND a.read_at < b.read_at"
        " AND a.cumulative_milli > b.cumulative_milli",
        "meter readings never go backwards",
        "{n} backwards meter reading pair(s)",
        "fail",
    ),
    (
        "batch_metering",
        "batch_metering",
        "SELECT COUNT(*) AS n FROM batch_metering WHERE quantity_milli < 0 OR cost_cents < 0",
        "batch metering quantities and costs are non-negative",
        "{n} negative batch metering row(s)",
        "fail",
    ),
    (
        "load_plan_capacity",
        "load_plan_loads",
        "SELECT COUNT(*) AS n FROM load_plan_loads l"
        " JOIN machines m ON m.id = l.machine_id"
        " WHERE l.weight_grams > m.capacity_grams",
        "planned loads fit machine capacity",
        "{n} planned load(s) over capacity",
        "fail",
    ),
)

# The default-plant check historically sits between repair accounting
# and open downtime; keep the doctor output order stable.
_DEFAULT_PLANT_AFTER = "repair_accounting"


def _default_plant(db: Database, checks: list[dict[str, Any]]) -> None:
    row = db.query_one("SELECT COUNT(*) AS n FROM plants WHERE is_default = 1")
    defaults = int(row["n"]) if row else 0
    checks.append(
        _check(
            "default_plant",
            "ok" if defaults <= 1 else "fail",
            f"{defaults} default plant(s)",
        )
    )


def core_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    violations = db.query("PRAGMA foreign_key_check")
    checks.append(
        _check(
            "foreign_keys",
            "ok" if not violations else "fail",
            "no violations" if not violations else f"{len(violations)} violation(s)",
        )
    )
    for name, table, sql, ok, bad, status in _COUNT_CHECKS:
        if table in table_set:
            _count_check(db, checks, name, sql, ok, bad, status=status)
        if name == _DEFAULT_PLANT_AFTER and "plants" in table_set:
            _default_plant(db, checks)
    return checks
