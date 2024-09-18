"""Customer carbon statements allocated from a report total.

Wash batches are not customer-owned in this system, so a customer
statement allocates the report's included-scope total across
customers by a stated, recorded basis: the weight actually
delivered to each customer in the period, or the weight actually
collected from them, from completed deliveries. Allocation is
largest-remainder in milli-grams, so statements sum to the plant
total exactly -- no rounding residue is left unallocated and no
gram is counted twice. One statement run per report enforces the
no-double-counting rule structurally: a restated report gets its
own run, and the superseded report's statements stay as issued.
Customers with no weight on the chosen basis receive no statement
and are named as excluded in the run result.
"""

from __future__ import annotations

from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.esg_common import (
    create_row,
    format_grams_milli,
    get_row,
    insert_child,
    largest_remainder,
    list_rows,
    ratio_bps,
    stamp,
)
from linenloop.esg_reports import get_report

BASES = ("delivered_weight", "collected_weight")
_BASIS_KIND = {"delivered_weight": "deliver", "collected_weight": "collect"}
_RUN_SELECT = (
    "SELECT x.*, r.code AS report_code FROM esg_statement_runs x"
    " JOIN esg_reports r ON r.id = x.report_id"
)
_STATEMENT_SELECT = (
    "SELECT x.*, cu.code AS customer_code, cu.name AS customer_name,"
    " run.code AS run_code, run.basis, run.methodology, r.code AS report_code,"
    " r.period_start, r.period_end FROM esg_customer_statements x"
    " JOIN customers cu ON cu.id = x.customer_id"
    " JOIN esg_statement_runs run ON run.id = x.run_id"
    " JOIN esg_reports r ON r.id = run.report_id"
)


def customer_weights(db: Database, period_start: str, period_end: str, basis: str) -> list[Row]:
    """Actual delivered/collected weight per customer in the period."""
    basis = v.require_choice(basis, BASES, "allocation basis")
    start, end = v.parse_period(period_start, period_end)
    return db.query(
        "SELECT cu.id AS customer_id, cu.code AS customer_code,"
        " COALESCE(SUM(COALESCE(dl.quantity_actual, 0) * i.weight_grams), 0) AS weight_grams"
        " FROM deliveries d JOIN contracts c ON c.id = d.contract_id"
        " JOIN customers cu ON cu.id = c.customer_id"
        " JOIN delivery_lines dl ON dl.delivery_id = d.id AND dl.kind = ?"
        " JOIN items i ON i.id = dl.item_id"
        " WHERE d.status = 'delivered' AND d.scheduled_on BETWEEN ? AND ?"
        " GROUP BY cu.id ORDER BY cu.code",
        (_BASIS_KIND[basis], start.isoformat(), end.isoformat()),
    )


def _methodology(report: Row, basis: str, customers: int) -> str:
    weight = "delivered to" if basis == "delivered_weight" else "collected from"
    return (
        f"Allocated from ESG report {report['code']} total "
        f"{format_grams_milli(int(report['total_grams_milli']))} g CO2e "
        f"(scopes {report['included_scopes']}, {report['boundary_approach']}, "
        f"{report['period_start']}..{report['period_end']}) across {customers} "
        f"customer(s) by actual linen weight {weight} each customer in the "
        "period, largest-remainder in milli-grams so statements sum to the "
        "report total exactly. Unfactored kinds are excluded and named on "
        "the report, never allocated as zero."
    )


@mutation
def run_statements(db: Database, actor: str, code: str, report_code: str, basis: str) -> Row:
    """Allocate one report's total to customers; one run per report."""
    code = v.require_code(code, "statement run code")
    basis = v.require_choice(basis, BASES, "allocation basis")
    report = get_report(db, report_code)
    if report["status"] == "superseded":
        raise StateError(f"ESG report {report_code} is superseded; run statements on its successor")
    existing = db.query_one(
        "SELECT code FROM esg_statement_runs WHERE report_id = ?", (report["id"],)
    )
    if existing:
        raise ConflictError(
            f"ESG report {report_code} already has statement run {existing['code']}; "
            "a second run would double-count its total"
        )
    weights = customer_weights(db, str(report["period_start"]), str(report["period_end"]), basis)
    included = [row for row in weights if int(row["weight_grams"]) > 0]
    excluded = [str(row["customer_code"]) for row in weights if int(row["weight_grams"]) <= 0]
    total = int(report["total_grams_milli"])
    if not included:
        raise ConflictError(
            f"no customer has {basis} in {report['period_start']}..{report['period_end']}; "
            "the report total cannot be allocated on this basis"
        )
    shares = largest_remainder(total, [int(row["weight_grams"]) for row in included])
    weight_total = sum(int(row["weight_grams"]) for row in included)
    run_id = create_row(
        db,
        actor,
        "esg_statement_runs",
        "esg_statement_run",
        "statement run",
        {
            "code": code,
            "report_id": int(report["id"]),
            "basis": basis,
            "total_grams_milli": total,
            "allocated_grams_milli": sum(shares),
            "customers": len(included),
            "methodology": _methodology(report, basis, len(included)),
            "actor": actor,
            "created_at": stamp(),
        },
        {
            "code": code,
            "report": report_code,
            "basis": basis,
            "total_grams_milli": total,
        },
    )
    for row, share in zip(included, shares, strict=True):
        insert_child(
            db,
            "esg_customer_statements",
            {
                "code": f"{code}-{row['customer_code']}",
                "run_id": run_id,
                "customer_id": int(row["customer_id"]),
                "weight_grams": int(row["weight_grams"]),
                "share_bps": ratio_bps(int(row["weight_grams"]), weight_total),
                "allocated_grams_milli": share,
                "status": "issued",
                "created_at": stamp(),
            },
        )
    result = get_run(db, code)
    result["excluded_customers"] = excluded
    result["unallocated_grams_milli"] = total - sum(shares)
    return result


def get_run(db: Database, code: str) -> Row:
    return get_row(db, _RUN_SELECT, code, "statement run")


def list_statements(
    db: Database,
    run_code: str | None = None,
    customer_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    return list_rows(
        db,
        _STATEMENT_SELECT,
        "x.code",
        limit,
        ("run.code", run_code),
        ("cu.code", customer_code),
    )


def get_statement(db: Database, code: str) -> Row:
    return get_row(db, _STATEMENT_SELECT, code, "customer statement")


def reconcile_run(db: Database, code: str) -> dict[str, Any]:
    """Re-derive the run's arithmetic from its statements and report."""
    run = get_run(db, code)
    statements = list_statements(db, run_code=code, limit=10000)
    allocated = sum(int(row["allocated_grams_milli"]) for row in statements)
    report = get_report(db, str(run["report_code"]))
    return {
        "code": code,
        "report_code": run["report_code"],
        "basis": run["basis"],
        "report_total_grams_milli": int(report["total_grams_milli"]),
        "run_total_grams_milli": int(run["total_grams_milli"]),
        "allocated_grams_milli": allocated,
        "statements": len(statements),
        "share_bps_total": sum(int(row["share_bps"]) for row in statements),
        "reconciled": allocated
        == int(report["total_grams_milli"])
        == int(run["total_grams_milli"]),
        "methodology": run["methodology"],
    }


def weights_preview(db: Database, period_start: str, period_end: str, basis: str) -> dict[str, Any]:
    """Allocation weights for a period before any run is committed.

    Lets an operator see who would receive a statement and at what
    share -- and who would be excluded for having no weight on the
    basis -- before the one-run-per-report rule makes it final.
    """
    rows = customer_weights(db, period_start, period_end, basis)
    total_weight = sum(int(row["weight_grams"]) for row in rows)
    return {
        "period_start": period_start,
        "period_end": period_end,
        "basis": basis,
        "total_weight_grams": total_weight,
        "customers": [
            {
                "customer_code": str(row["customer_code"]),
                "weight_grams": int(row["weight_grams"]),
                "share_bps": ratio_bps(int(row["weight_grams"]), total_weight),
            }
            for row in rows
        ],
        "excluded_customers": [
            str(row["customer_code"]) for row in rows if int(row["weight_grams"]) <= 0
        ],
    }


def customer_history(db: Database, customer_code: str) -> list[Row]:
    """Every statement issued to one customer, oldest period first."""
    from linenloop.customers import get_customer

    get_customer(db, customer_code)
    rows = list_statements(db, customer_code=customer_code, limit=10000)
    return sorted(rows, key=lambda row: (str(row["period_start"]), str(row["code"])))
