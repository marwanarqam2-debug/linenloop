"""Cash-flow forecasting from receivables and payables.

The forecast is deliberately mechanical and explainable: open invoice
balances land in the week of their due date (overdue balances in the
first week), approved supplier invoices leave in their due week, and
held deposits are shown as a contingent outflow in the final week
only when the caller asks. No payment-behaviour model is invented;
the assumptions are the due dates already in the system, stated on
the run. Runs are stored so forecast-versus-actual can be reviewed.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from linenloop.db import Database, Row, mutation, utc_now
from linenloop.records import ensure_new_code, fetch_by_code
from linenloop.validation import check_listing, parse_date, require_code, require_int


def _week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _open_receivables(db: Database) -> list[Row]:
    return db.query(
        "SELECT i.code, i.due_on, c.code AS customer_code,"
        " i.total_cents"
        " - COALESCE((SELECT SUM(amount_cents) FROM payments p"
        "     WHERE p.invoice_id = i.id), 0)"
        " - COALESCE((SELECT SUM(amount_cents) FROM credit_notes cn"
        "     WHERE cn.invoice_id = i.id AND cn.status = 'issued'), 0)"
        " - COALESCE((SELECT SUM(amount_cents) FROM deposit_applications da"
        "     WHERE da.invoice_id = i.id), 0) AS balance_cents"
        " FROM invoices i JOIN customers c ON c.id = i.customer_id"
        " WHERE i.status IN ('issued', 'overdue') AND i.due_on IS NOT NULL"
        " ORDER BY i.due_on, i.code"
    )


def _open_payables(db: Database) -> list[Row]:
    return db.query(
        "SELECT si.code, si.due_on, s.code AS supplier_code,"
        " si.amount_cents - COALESCE((SELECT SUM(amount_cents)"
        "   FROM supplier_payments sp WHERE sp.supplier_invoice_id = si.id), 0)"
        "   AS balance_cents"
        " FROM supplier_invoices si JOIN suppliers s ON s.id = si.supplier_id"
        " WHERE si.status IN ('approved', 'matched', 'received')"
        " ORDER BY si.due_on, si.code"
    )


def forecast_lines(
    db: Database, as_of: str, horizon_weeks: int, opening_cents: int, include_deposits: bool = False
) -> list[dict[str, Any]]:
    """Weekly inflow/outflow buckets without storing anything."""
    start_day = parse_date(as_of, "as of")
    require_int(horizon_weeks, "horizon weeks", minimum=1, maximum=52)
    first_week = _week_start(start_day)
    weeks = [first_week + timedelta(weeks=index) for index in range(horizon_weeks)]
    inflow = dict.fromkeys(weeks, 0)
    outflow = dict.fromkeys(weeks, 0)

    def bucket(due: str) -> date | None:
        week = _week_start(parse_date(due, "due date"))
        if week < first_week:
            return first_week  # overdue lands immediately
        return week if week in inflow else None

    for row in _open_receivables(db):
        balance = int(row["balance_cents"])
        week = bucket(str(row["due_on"])) if balance > 0 else None
        if week is not None:
            inflow[week] += balance
    for row in _open_payables(db):
        balance = int(row["balance_cents"])
        week = bucket(str(row["due_on"])) if balance > 0 else None
        if week is not None:
            outflow[week] += balance
    if include_deposits:
        held = db.query_one(
            "SELECT COALESCE(SUM(d.amount_cents"
            " - COALESCE((SELECT SUM(amount_cents) FROM deposit_applications da"
            "     WHERE da.deposit_id = d.id), 0)), 0) AS held"
            " FROM deposits d WHERE d.status IN ('held', 'partly_applied')"
        )
        outflow[weeks[-1]] += int(held["held"]) if held else 0
    lines: list[dict[str, Any]] = []
    closing = opening_cents
    for week in weeks:
        net = inflow[week] - outflow[week]
        closing += net
        lines.append(
            {
                "week_start": week.isoformat(),
                "inflow_cents": inflow[week],
                "outflow_cents": outflow[week],
                "net_cents": net,
                "closing_cents": closing,
            }
        )
    return lines


@mutation
def run_forecast(
    db: Database,
    actor: str,
    code: str,
    as_of: str,
    horizon_weeks: int,
    opening_cents: int,
    include_deposits: bool = False,
) -> Row:
    code = require_code(code)
    ensure_new_code(db, "cashflow_runs", code, "cash-flow run")
    lines = forecast_lines(db, as_of, horizon_weeks, opening_cents, include_deposits)
    cursor = db.execute(
        "INSERT INTO cashflow_runs (code, as_of, horizon_weeks, opening_cents, actor,"
        " created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (
            code,
            parse_date(as_of, "as of").isoformat(),
            horizon_weeks,
            opening_cents,
            actor,
            utc_now(),
        ),
    )
    run_id = int(cursor.lastrowid or 0)
    for line in lines:
        db.execute(
            "INSERT INTO cashflow_lines (run_id, week_start, inflow_cents,"
            " outflow_cents, net_cents, closing_cents) VALUES (?, ?, ?, ?, ?, ?)",
            (
                run_id,
                line["week_start"],
                line["inflow_cents"],
                line["outflow_cents"],
                line["net_cents"],
                line["closing_cents"],
            ),
        )
    db.audit(
        actor,
        "cashflow.run",
        "cashflow_run",
        run_id,
        {"code": code, "weeks": horizon_weeks, "include_deposits": include_deposits},
    )
    return get_forecast(db, code)


def get_forecast(db: Database, code: str) -> Row:
    run = fetch_by_code(db, "SELECT * FROM cashflow_runs WHERE code = ?", code, "cash-flow run")
    run["lines"] = db.query(
        "SELECT week_start, inflow_cents, outflow_cents, net_cents, closing_cents"
        " FROM cashflow_lines WHERE run_id = ? ORDER BY week_start",
        (run["id"],),
    )
    closings = [int(line["closing_cents"]) for line in run["lines"]]
    run["lowest_closing_cents"] = min(closings) if closings else int(run["opening_cents"])
    run["negative_weeks"] = [
        str(line["week_start"]) for line in run["lines"] if int(line["closing_cents"]) < 0
    ]
    return run


def list_forecasts(db: Database, limit: int = 500) -> list[Row]:
    check_listing(limit)
    return db.query("SELECT * FROM cashflow_runs ORDER BY as_of, code LIMIT ?", (limit,))


def forecast_vs_actual(db: Database, code: str, as_of: str) -> dict[str, Any]:
    """Compare a stored forecast's elapsed weeks with cash that moved.

    Actual inflow is customer payments received in each elapsed week;
    actual outflow is supplier payments. Weeks not yet elapsed are
    reported as pending rather than compared against nothing.
    """
    run = get_forecast(db, code)
    today = parse_date(as_of, "as of")
    rows: list[dict[str, Any]] = []
    for line in run["lines"]:
        week = parse_date(str(line["week_start"]), "week start")
        week_end = week + timedelta(days=6)
        if week_end > today:
            rows.append(
                {**line, "actual_inflow_cents": None, "actual_outflow_cents": None, "pending": True}
            )
            continue
        inflow = db.query_one(
            "SELECT COALESCE(SUM(amount_cents), 0) AS total FROM customer_payments"
            " WHERE paid_on BETWEEN ? AND ?",
            (week.isoformat(), week_end.isoformat()),
        )
        outflow = db.query_one(
            "SELECT COALESCE(SUM(amount_cents), 0) AS total FROM supplier_payments"
            " WHERE paid_on BETWEEN ? AND ?",
            (week.isoformat(), week_end.isoformat()),
        )
        rows.append(
            {
                **line,
                "actual_inflow_cents": int(inflow["total"]) if inflow else 0,
                "actual_outflow_cents": int(outflow["total"]) if outflow else 0,
                "pending": False,
            }
        )
    return {"code": code, "as_of": today.isoformat(), "weeks": rows}
