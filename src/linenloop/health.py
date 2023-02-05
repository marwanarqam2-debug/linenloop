"""Health and doctor checks: is this database safe to operate on?

``health`` is the cheap liveness probe a container healthcheck runs:
integrity plus schema version. ``doctor`` is the deeper audit an operator
runs when something feels wrong: foreign keys, negative stock, invoice
arithmetic, and record counts for every table. Both report each check
explicitly instead of collapsing to a bare pass/fail, and neither writes.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_access import access_checks
from linenloop.health_common import check as _check
from linenloop.health_common import count_check as _count_check
from linenloop.health_customer import customer_checks
from linenloop.health_dataplat import dataplat_checks
from linenloop.health_finance import finance_checks
from linenloop.health_logistics import logistics_checks
from linenloop.health_pieces import piece_checks
from linenloop.health_simulation import simulation_checks
from linenloop.health_sustainability import sustainability_checks
from linenloop.health_workflow import workflow_checks
from linenloop.migrations import MIGRATIONS

LATEST_SCHEMA = MIGRATIONS[-1][0]


def _schema_version(db: Database) -> int:
    exists = db.query_one(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'schema_version'"
    )
    if exists is None:
        return 0
    row = db.query_one("SELECT version FROM schema_version")
    return int(row["version"]) if row else 0


def _user_tables(db: Database) -> list[str]:
    rows = db.query(
        "SELECT name FROM sqlite_master WHERE type = 'table'"
        " AND name NOT LIKE 'sqlite_%' AND name != 'schema_version' ORDER BY name"
    )
    return [str(row["name"]) for row in rows]


def _integrity(db: Database) -> dict[str, Any]:
    row = db.query_one("PRAGMA integrity_check")
    result = str(next(iter(row.values()))) if row else "no result"
    return _check("integrity", "ok" if result == "ok" else "fail", result)


def _schema(db: Database) -> dict[str, Any]:
    version = _schema_version(db)
    if version == 0:
        return _check("schema", "fail", "database is not initialised; run init")
    if version < LATEST_SCHEMA:
        return _check(
            "schema", "warn", f"schema version {version}, latest is {LATEST_SCHEMA}; run init"
        )
    if version > LATEST_SCHEMA:
        return _check(
            "schema",
            "fail",
            f"schema version {version} is newer than this build understands ({LATEST_SCHEMA})",
        )
    return _check("schema", "ok", f"schema version {version}")


def quick_health(db: Database) -> dict[str, Any]:
    """Liveness probe: integrity and schema, nothing expensive."""
    checks = [_integrity(db), _schema(db)]
    status = "ok" if all(check["status"] == "ok" for check in checks) else "fail"
    return {
        "status": status,
        "schema_version": _schema_version(db),
        "checks": checks,
    }


def health_report(db: Database) -> dict[str, Any]:
    """Full doctor report: every check, counts, and an overall status."""
    tables = _user_tables(db)
    table_set = set(tables)
    checks = [_integrity(db), _schema(db)]

    violations = db.query("PRAGMA foreign_key_check")
    checks.append(
        _check(
            "foreign_keys",
            "ok" if not violations else "fail",
            "no violations" if not violations else f"{len(violations)} violation(s)",
        )
    )

    if "stock_balances" in table_set:
        row = db.query_one("SELECT COUNT(*) AS n FROM stock_balances WHERE quantity < 0")
        negative = int(row["n"]) if row else 0
        checks.append(
            _check(
                "stock_balances",
                "ok" if negative == 0 else "fail",
                "no negative balances" if negative == 0 else f"{negative} negative balance(s)",
            )
        )
    if "invoices" in table_set:
        row = db.query_one(
            "SELECT COUNT(*) AS n FROM invoices WHERE total_cents != subtotal_cents + tax_cents"
        )
        mismatched = int(row["n"]) if row else 0
        checks.append(
            _check(
                "invoice_totals",
                "ok" if mismatched == 0 else "fail",
                "totals reconcile" if mismatched == 0 else f"{mismatched} invoice(s) do not add up",
            )
        )
        row = db.query_one(
            "SELECT COUNT(*) AS n FROM invoices inv"
            " WHERE (SELECT COALESCE(SUM(amount_cents), 0) FROM payments p"
            "        WHERE p.invoice_id = inv.id) > inv.total_cents"
        )
        overpaid = int(row["n"]) if row else 0
        checks.append(
            _check(
                "payments",
                "ok" if overpaid == 0 else "fail",
                "no overpayments" if overpaid == 0 else f"{overpaid} overpaid invoice(s)",
            )
        )

    if "transfers" in table_set:
        row = db.query_one(
            "SELECT COUNT(*) AS n FROM transfer_lines"
            " WHERE received_quantity + damaged_quantity + lost_quantity"
            "   + returned_quantity > quantity"
        )
        over = int(row["n"]) if row else 0
        checks.append(
            _check(
                "transfer_accounting",
                "ok" if over == 0 else "fail",
                "transfer lines account within quantity"
                if over == 0
                else f"{over} transfer line(s) over-accounted",
            )
        )
    if "repair_orders" in table_set:
        row = db.query_one(
            "SELECT COUNT(*) AS n FROM repair_lines"
            " WHERE inspected_quantity > quantity"
            "   OR repairable_quantity + condemned_quantity + returned_quantity"
            "      != inspected_quantity"
            "   OR repaired_quantity > repairable_quantity"
        )
        bad = int(row["n"]) if row else 0
        checks.append(
            _check(
                "repair_accounting",
                "ok" if bad == 0 else "fail",
                "repair outcomes reconcile"
                if bad == 0
                else f"{bad} repair line(s) do not reconcile",
            )
        )
    if "plants" in table_set:
        row = db.query_one("SELECT COUNT(*) AS n FROM plants WHERE is_default = 1")
        defaults = int(row["n"]) if row else 0
        checks.append(
            _check(
                "default_plant",
                "ok" if defaults <= 1 else "fail",
                f"{defaults} default plant(s)",
            )
        )
    if "machines" in table_set:
        row = db.query_one("SELECT COUNT(*) AS n FROM maintenance_events WHERE ended_at IS NULL")
        open_events = int(row["n"]) if row else 0
        checks.append(
            _check(
                "open_downtime",
                "ok" if open_events == 0 else "warn",
                "no open downtime"
                if open_events == 0
                else f"{open_events} machine(s) still in downtime",
            )
        )

    if "payment_allocations" in table_set:
        row = db.query_one(
            "SELECT COUNT(*) AS n FROM customer_payments cp"
            " WHERE (SELECT COALESCE(SUM(amount_cents), 0) FROM payment_allocations pa"
            "        WHERE pa.customer_payment_id = cp.id) > cp.amount_cents"
        )
        over = int(row["n"]) if row else 0
        checks.append(
            _check(
                "payment_allocations",
                "ok" if over == 0 else "fail",
                "allocations within payments" if over == 0 else f"{over} payment(s) over-allocated",
            )
        )
    if "credit_notes" in table_set:
        row = db.query_one(
            "SELECT COUNT(*) AS n FROM invoices inv"
            " WHERE (SELECT COALESCE(SUM(amount_cents), 0) FROM credit_notes cn"
            "        WHERE cn.invoice_id = inv.id AND cn.status = 'issued')"
            "       + (SELECT COALESCE(SUM(amount_cents), 0) FROM payments p"
            "          WHERE p.invoice_id = inv.id) > inv.total_cents"
        )
        over = int(row["n"]) if row else 0
        checks.append(
            _check(
                "credit_notes",
                "ok" if over == 0 else "fail",
                "credits and payments within invoice totals"
                if over == 0
                else f"{over} invoice(s) over-credited",
            )
        )
    if "error_events" in table_set:
        row = db.query_one("SELECT COUNT(*) AS n FROM error_events WHERE status = 'open'")
        open_errors = int(row["n"]) if row else 0
        checks.append(
            _check(
                "error_events",
                "ok" if open_errors == 0 else "warn",
                "no unresolved internal errors"
                if open_errors == 0
                else f"{open_errors} unresolved internal error(s); see errors list",
            )
        )

    if "roster_shifts" in table_set:
        row = db.query_one(
            "SELECT COUNT(*) AS n FROM roster_shifts a JOIN roster_shifts b"
            " ON a.staff_id = b.staff_id AND a.id < b.id"
            " AND a.status IN ('planned', 'confirmed', 'completed')"
            " AND b.status IN ('planned', 'confirmed', 'completed')"
            " AND a.starts_at < b.ends_at AND b.starts_at < a.ends_at"
        )
        overlaps = int(row["n"]) if row else 0
        checks.append(
            _check(
                "roster_overlaps",
                "ok" if overlaps == 0 else "fail",
                "no overlapping roster shifts"
                if overlaps == 0
                else f"{overlaps} overlapping roster shift pair(s)",
            )
        )
    if "inspections" in table_set:
        row = db.query_one(
            "SELECT COUNT(*) AS n FROM inspections i"
            " WHERE (SELECT COALESCE(SUM(quantity), 0) FROM inspection_defects x"
            "        WHERE x.inspection_id = i.id) > i.sample_size"
        )
        over = int(row["n"]) if row else 0
        checks.append(
            _check(
                "inspection_accounting",
                "ok" if over == 0 else "fail",
                "inspection defects within samples"
                if over == 0
                else f"{over} inspection(s) record more defects than sampled",
            )
        )
    if "incidents" in table_set:
        row = db.query_one(
            "SELECT COUNT(*) AS n FROM incidents i WHERE i.status = 'closed'"
            " AND EXISTS (SELECT 1 FROM corrective_actions a"
            "   WHERE a.incident_id = i.id"
            "   AND a.status NOT IN ('verified', 'cancelled'))"
        )
        bad = int(row["n"]) if row else 0
        checks.append(
            _check(
                "incident_actions",
                "ok" if bad == 0 else "fail",
                "closed incidents have no open actions"
                if bad == 0
                else f"{bad} closed incident(s) still have open actions",
            )
        )
    if "staff" in table_set:
        row = db.query_one(
            "SELECT COUNT(*) AS n FROM staff WHERE role = 'driver'"
            " AND status = 'active' AND licence_class = ''"
        )
        unlicensed = int(row["n"]) if row else 0
        checks.append(
            _check(
                "driver_licences",
                "ok" if unlicensed == 0 else "warn",
                "every active driver holds a licence class"
                if unlicensed == 0
                else f"{unlicensed} active driver(s) without a licence class",
            )
        )

    if "purchase_orders" in table_set:
        row = db.query_one(
            "SELECT COUNT(*) AS n FROM purchase_order_lines WHERE received_quantity > quantity"
        )
        over = int(row["n"]) if row else 0
        checks.append(
            _check(
                "purchase_order_receipts",
                "ok" if over == 0 else "fail",
                "receipts within ordered quantities"
                if over == 0
                else f"{over} order line(s) over-received",
            )
        )
    if "consumables" in table_set:
        row = db.query_one("SELECT COUNT(*) AS n FROM consumable_balances WHERE quantity < 0")
        negative = int(row["n"]) if row else 0
        checks.append(
            _check(
                "consumable_balances",
                "ok" if negative == 0 else "fail",
                "no negative consumable balances"
                if negative == 0
                else f"{negative} negative consumable balance(s)",
            )
        )
        row = db.query_one(
            "SELECT COUNT(*) AS n FROM consumable_balances b"
            " WHERE b.quantity != COALESCE((SELECT SUM(l.quantity_remaining)"
            "   FROM stock_layers l WHERE l.consumable_id = b.consumable_id"
            "   AND l.plant_id = b.plant_id), 0)"
        )
        drift = int(row["n"]) if row else 0
        checks.append(
            _check(
                "consumable_layers",
                "ok" if drift == 0 else "warn",
                "consumable balances reconcile to FIFO layers"
                if drift == 0
                else f"{drift} consumable balance(s) differ from layer totals",
            )
        )
    if "supplier_invoices" in table_set:
        row = db.query_one(
            "SELECT COUNT(*) AS n FROM supplier_invoices inv"
            " WHERE (SELECT COALESCE(SUM(amount_cents), 0) FROM supplier_payments pay"
            "        WHERE pay.supplier_invoice_id = inv.id) > inv.amount_cents"
        )
        overpaid = int(row["n"]) if row else 0
        checks.append(
            _check(
                "supplier_payments",
                "ok" if overpaid == 0 else "fail",
                "supplier payments within invoice amounts"
                if overpaid == 0
                else f"{overpaid} supplier invoice(s) overpaid",
            )
        )

    def count_check(name: str, table: str, sql: str, ok: str, bad: str) -> None:
        if table in table_set:
            _count_check(db, checks, name, sql, ok, bad)

    count_check(
        "deposit_balances",
        "deposits",
        "SELECT COUNT(*) AS n FROM deposits d WHERE"
        " (SELECT COALESCE(SUM(amount_cents), 0) FROM deposit_applications a"
        "  WHERE a.deposit_id = d.id) > d.amount_cents",
        "deposits never overdrawn",
        "{n} deposit(s) overdrawn",
    )
    count_check(
        "statement_identity",
        "statements",
        "SELECT COUNT(*) AS n FROM statements WHERE closing_cents !="
        " opening_cents + invoiced_cents - paid_cents - credited_cents",
        "statement identities reconcile",
        "{n} statement(s) do not reconcile",
    )
    count_check(
        "claim_settlements",
        "claims",
        "SELECT COUNT(*) AS n FROM claims WHERE settled_cents > claimed_cents",
        "claim settlements within amounts claimed",
        "{n} claim(s) settled above claimed",
    )
    count_check(
        "tax_rate_overlaps",
        "tax_rates",
        "SELECT COUNT(*) AS n FROM tax_rates a JOIN tax_rates b"
        " ON a.jurisdiction_id = b.jurisdiction_id AND a.id < b.id"
        " AND a.effective_from <= COALESCE(b.effective_to, '9999-12-31')"
        " AND b.effective_from <= COALESCE(a.effective_to, '9999-12-31')",
        "tax rates never overlap",
        "{n} overlapping tax rate pair(s)",
    )

    count_check(
        "meter_readings",
        "meter_readings",
        "SELECT COUNT(*) AS n FROM meter_readings a JOIN meter_readings b"
        " ON a.meter_id = b.meter_id AND a.read_at < b.read_at"
        " AND a.cumulative_milli > b.cumulative_milli",
        "meter readings never go backwards",
        "{n} backwards meter reading pair(s)",
    )
    count_check(
        "batch_metering",
        "batch_metering",
        "SELECT COUNT(*) AS n FROM batch_metering WHERE quantity_milli < 0 OR cost_cents < 0",
        "batch metering quantities and costs are non-negative",
        "{n} negative batch metering row(s)",
    )
    count_check(
        "load_plan_capacity",
        "load_plan_loads",
        "SELECT COUNT(*) AS n FROM load_plan_loads l JOIN machines m ON m.id = l.machine_id"
        " WHERE l.weight_grams > m.capacity_grams",
        "planned loads fit machine capacity",
        "{n} planned load(s) over capacity",
    )

    checks.extend(piece_checks(db, table_set))
    checks.extend(customer_checks(db, table_set))
    checks.extend(finance_checks(db, table_set))
    checks.extend(sustainability_checks(db, table_set))
    checks.extend(access_checks(db, table_set))
    checks.extend(workflow_checks(db, table_set))
    checks.extend(simulation_checks(db, table_set))
    checks.extend(dataplat_checks(db, table_set))
    checks.extend(logistics_checks(db, table_set))

    counts: dict[str, int] = {}
    for table in tables:
        # Table names come from sqlite_master, never from user input.
        row = db.query_one(f"SELECT COUNT(*) AS n FROM {table}")  # noqa: S608
        counts[table] = int(row["n"]) if row else 0

    if any(check["status"] == "fail" for check in checks):
        status = "fail"
    elif any(check["status"] == "warn" for check in checks):
        status = "warn"
    else:
        status = "ok"
    return {
        "status": status,
        "schema_version": _schema_version(db),
        "checks": checks,
        "counts": counts,
    }
