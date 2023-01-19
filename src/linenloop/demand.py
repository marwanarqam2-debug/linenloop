"""Demand service: forecast runs, par advice, recurring generation.

History is what was actually delivered per contract and item, zero-filled
across calendar days so weekday seasonality reflects real delivery
patterns. Forecast runs persist their points so a recommendation can be
audited later against what happened. Recurring generation plans through
:mod:`linenloop.recurring` and applies through the ordinary delivery
functions, so generated deliveries obey every rule manual ones do.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from linenloop.contracts import get_contract, list_contract_lines, list_contracts
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.deliveries import add_delivery_line, plan_delivery
from linenloop.errors import ValidationError
from linenloop.forecasting import (
    Backtest,
    Observation,
    ParRecommendation,
    backtest,
    forecast,
    recommend_par,
)
from linenloop.inventory import customer_stock
from linenloop.items import get_item
from linenloop.records import ensure_new_code, fetch_by_code
from linenloop.recurring import ContractTerms, GenerationPlan, plan_many
from linenloop.validation import parse_date, parse_weekdays, require_int


def delivered_quantities(
    db: Database, contract_code: str, item_code: str
) -> list[tuple[date, int, int]]:
    """Delivered quantity per day for one contract item, oldest first.

    The one home for this query: forecasting, demand scenarios and
    seasonality all read the same delivered history, and a second
    copy would eventually disagree about what counts as delivered.
    """
    contract = get_contract(db, contract_code)
    item = get_item(db, item_code)
    rows = db.query(
        "SELECT d.scheduled_on AS day, SUM(dl.quantity_actual) AS quantity,"
        " COUNT(DISTINCT d.id) AS deliveries"
        " FROM delivery_lines dl JOIN deliveries d ON d.id = dl.delivery_id"
        " WHERE d.contract_id = ? AND dl.item_id = ? AND dl.kind = 'deliver'"
        "   AND d.status = 'delivered' AND COALESCE(dl.quantity_actual, 0) > 0"
        " GROUP BY d.scheduled_on ORDER BY d.scheduled_on",
        (contract["id"], item["id"]),
    )
    if not rows:
        raise ValidationError(f"no delivered history for {item_code} on contract {contract_code}")
    return [
        (parse_date(str(row["day"])), int(row["quantity"]), int(row["deliveries"])) for row in rows
    ]


def delivery_history(
    db: Database, contract_code: str, item_code: str, lookback_days: int = 180
) -> list[Observation]:
    """Daily delivered quantities, zero-filled, oldest first."""
    require_int(lookback_days, "lookback days", 7, 3650)
    rows = delivered_quantities(db, contract_code, item_code)
    by_day = {day: float(quantity) for day, quantity, _ in rows}
    last = max(by_day)
    first = max(min(by_day), last - timedelta(days=lookback_days - 1))
    history: list[Observation] = []
    cursor = first
    while cursor <= last:
        history.append(Observation(cursor, by_day.get(cursor, 0.0)))
        cursor += timedelta(days=1)
    return history


@mutation
def create_forecast_run(
    db: Database,
    actor: str,
    code: str,
    contract_code: str,
    item_code: str,
    horizon_days: int = 14,
    lookback_days: int = 180,
) -> Row:
    ensure_new_code(db, "forecast_runs", code, "forecast run")
    contract = get_contract(db, contract_code)
    item = get_item(db, item_code)
    history = delivery_history(db, contract_code, item_code, lookback_days)
    result = forecast(history, horizon_days)
    cursor = db.execute(
        "INSERT INTO forecast_runs (code, contract_id, item_id, horizon_days,"
        " level, trend_per_day, residual_stddev, observations, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            contract["id"],
            item["id"],
            horizon_days,
            round(result.level, 4),
            round(result.trend_per_day, 6),
            round(result.residual_stddev, 4),
            result.observations,
            utc_now(),
        ),
    )
    run_id = int(cursor.lastrowid or 0)
    for point in result.points:
        db.execute(
            "INSERT INTO forecast_lines (run_id, day, expected, low, high) VALUES (?, ?, ?, ?, ?)",
            (
                run_id,
                point.day.isoformat(),
                round(point.expected, 2),
                round(point.low, 2),
                round(point.high, 2),
            ),
        )
    db.audit(
        actor,
        "forecast.create",
        "forecast_run",
        run_id,
        {"code": code, "contract": contract_code, "item": item_code},
    )
    return get_forecast_run(db, code)


def get_forecast_run(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        "SELECT r.*, c.code AS contract_code, i.code AS item_code,"
        " COALESCE((SELECT SUM(expected) FROM forecast_lines WHERE run_id = r.id), 0)"
        "   AS total_expected"
        " FROM forecast_runs r JOIN contracts c ON c.id = r.contract_id"
        " JOIN items i ON i.id = r.item_id WHERE r.code = ?",
        code,
        "forecast run",
        "forecast code",
    )


def list_forecast_runs(
    db: Database, contract_code: str | None = None, limit: int = 500
) -> list[Row]:
    require_int(limit, "limit", 1, 10000)
    return db.query(
        "SELECT r.*, c.code AS contract_code, i.code AS item_code"
        " FROM forecast_runs r JOIN contracts c ON c.id = r.contract_id"
        " JOIN items i ON i.id = r.item_id"
        " WHERE (? IS NULL OR c.code = ?) ORDER BY r.id DESC LIMIT ?",
        (contract_code, contract_code, limit),
    )


def list_forecast_lines(db: Database, code: str) -> list[Row]:
    run = get_forecast_run(db, code)
    return db.query(
        "SELECT day, expected, low, high FROM forecast_lines WHERE run_id = ? ORDER BY day",
        (run["id"],),
    )


def par_advice(
    db: Database,
    contract_code: str,
    lead_days: int = 3,
    service_level_percent: int = 95,
    lookback_days: int = 180,
) -> list[dict[str, Any]]:
    """Recommended par per contract line, against the current par.

    Lines without enough delivered history report the reason instead of
    a fabricated number.
    """
    contract = get_contract(db, contract_code)
    advice: list[dict[str, Any]] = []
    for line in list_contract_lines(db, contract_code):
        item_code = str(line["item_code"])
        entry: dict[str, Any] = {
            "contract_code": contract["code"],
            "item_code": item_code,
            "current_par": int(line["par_level"]),
        }
        try:
            history = delivery_history(db, contract_code, item_code, lookback_days)
            rec: ParRecommendation = recommend_par(
                history,
                lead_days,
                service_level_percent=service_level_percent,
                current_par=int(line["par_level"]),
            )
        except ValidationError as exc:
            entry["error"] = exc.message
            entry["recommended_par"] = None
        else:
            entry.update(
                {
                    "expected_lead_demand": round(rec.expected_lead_demand, 2),
                    "safety_stock": round(rec.safety_stock, 2),
                    "recommended_par": rec.recommended_par,
                    "change": rec.change,
                    "observations": len(history),
                }
            )
        advice.append(entry)
    return advice


def forecast_backtest(
    db: Database,
    contract_code: str,
    item_code: str,
    horizon_days: int = 7,
    lookback_days: int = 180,
) -> dict[str, Any]:
    history = delivery_history(db, contract_code, item_code, lookback_days)
    score: Backtest = backtest(history, horizon_days)
    return {
        "contract_code": contract_code,
        "item_code": item_code,
        "horizon_days": score.horizon_days,
        "points": score.points,
        "mean_absolute_error": round(score.mean_absolute_error, 2),
        "mean_absolute_percent_error": (
            round(score.mean_absolute_percent_error, 2)
            if score.mean_absolute_percent_error is not None
            else None
        ),
        "bias": round(score.bias, 2),
        "interval_coverage_bps": score.interval_coverage_bps,
    }


def _terms_for(db: Database, contract: Row) -> ContractTerms:
    par_levels = {
        str(line["item_code"]): int(line["par_level"])
        for line in list_contract_lines(db, str(contract["code"]))
    }
    return ContractTerms(
        code=str(contract["code"]),
        weekdays=parse_weekdays(str(contract["delivery_weekdays"])),
        starts_on=parse_date(str(contract["starts_on"])),
        ends_on=parse_date(str(contract["ends_on"])) if contract["ends_on"] else None,
        status=str(contract["status"]),
        par_levels=par_levels,
    )


def plan_recurring(
    db: Database,
    start: str,
    end: str,
    contract_code: str | None = None,
) -> GenerationPlan:
    """Preview recurring generation; writes nothing."""
    window_start = parse_date(start, "window start")
    window_end = parse_date(end, "window end")
    contracts = (
        [get_contract(db, contract_code)]
        if contract_code
        else list_contracts(db, status="active", limit=10000)
    )
    existing: dict[str, set[date]] = {}
    on_site: dict[str, dict[str, int]] = {}
    for contract in contracts:
        rows = db.query(
            "SELECT scheduled_on FROM deliveries"
            " WHERE contract_id = ? AND status != 'cancelled'"
            "   AND scheduled_on BETWEEN ? AND ?",
            (contract["id"], window_start.isoformat(), window_end.isoformat()),
        )
        existing[str(contract["code"])] = {parse_date(str(r["scheduled_on"])) for r in rows}
        on_site[str(contract["code"])] = {
            str(row["item_code"]): int(row["quantity"])
            for row in customer_stock(db, str(contract["customer_code"]))
        }
    codes = {
        str(row["code"])
        for row in db.query(
            "SELECT code FROM deliveries WHERE scheduled_on BETWEEN ? AND ?",
            (window_start.isoformat(), window_end.isoformat()),
        )
    }
    return plan_many(
        [_terms_for(db, contract) for contract in contracts],
        window_start,
        window_end,
        existing=existing,
        existing_codes=codes,
        on_site_by_contract=on_site,
    )


@mutation
def generate_recurring(
    db: Database,
    actor: str,
    start: str,
    end: str,
    contract_code: str | None = None,
) -> dict[str, Any]:
    """Create the planned deliveries; conflicts are reported, not hidden."""
    plan = plan_recurring(db, start, end, contract_code)
    created: list[str] = []
    for delivery in plan.deliveries:
        plan_delivery(
            db,
            actor,
            delivery.code,
            delivery.contract_code,
            delivery.scheduled_on.isoformat(),
        )
        for line in delivery.lines:
            add_delivery_line(db, actor, delivery.code, line.item_code, line.kind, line.quantity)
        created.append(delivery.code)
    db.audit(
        actor,
        "delivery.generate_recurring",
        "delivery",
        None,
        {"created": len(created), "skipped": len(plan.skipped), "from": start, "to": end},
    )
    return {
        "created": created,
        "skipped": [
            {
                "contract_code": skip.contract_code,
                "scheduled_on": skip.scheduled_on.isoformat(),
                "reason": skip.reason,
            }
            for skip in plan.skipped
        ],
        "total_pieces": plan.total_pieces,
    }
