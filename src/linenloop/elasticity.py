"""Price elasticity from log-log OLS, with honest uncertainty.

Quantity demanded against unit price, both logged: the slope is the
elasticity -- the percent quantity change per one percent price
change -- and it arrives with its standard error, t statistic,
p-value and confidence interval, because a point estimate from six
invoices is a rumour. Points come from invoice lines grouped by the
unit price actually charged for an item, or are supplied directly.
Insufficient points, a single price, or non-positive values fail
loudly: log of zero is not a small number, it is a data problem.
"""

from __future__ import annotations

import json
import math
from typing import Any

from linenloop import validation as v
from linenloop.analytics_stats import ols
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ValidationError
from linenloop.items import get_item
from linenloop.records import ensure_new_code, fetch_by_code, list_coded

MIN_POINTS = 3


def parse_price_points(text: str) -> list[tuple[int, int]]:
    """Parse ``price_cents:quantity,...`` supplied points."""
    points: list[tuple[int, int]] = []
    for part in text.split(","):
        token = part.strip()
        if not token:
            continue
        price, separator, quantity = token.partition(":")
        if not separator:
            raise ValidationError(f"points look like price_cents:quantity: {part!r}")
        try:
            points.append((int(price.strip()), int(quantity.strip())))
        except ValueError:
            raise ValidationError(f"point is not whole numbers: {part!r}") from None
    if not points:
        raise ValidationError("no points supplied")
    return points


def fit_elasticity(points: list[tuple[int, int]], confidence: float = 0.95) -> Row:
    """Log-log OLS fit; the slope is the elasticity."""
    if len(points) < MIN_POINTS:
        raise ValidationError(
            f"elasticity needs at least {MIN_POINTS} price/quantity points: {len(points)}"
        )
    for price_cents, quantity in points:
        if price_cents <= 0 or quantity <= 0:
            raise ValidationError(
                f"price and quantity must be positive to log: {price_cents}:{quantity}"
            )
    if len({price for price, _ in points}) < 2:
        raise ValidationError("elasticity is undefined when the price never varies")
    fit = ols(
        [math.log(price) for price, _ in points],
        [math.log(quantity) for _, quantity in points],
        confidence,
    )
    elasticity = fit.slope
    if fit.slope_ci_low <= -1.0 <= fit.slope_ci_high:
        verdict = "unit_elastic"
    elif elasticity < -1.0:
        verdict = "elastic"
    elif elasticity < 0:
        verdict = "inelastic"
    else:
        verdict = "positive_slope"
    return {
        "points_n": fit.n,
        "elasticity": round(elasticity, 4),
        "intercept": round(fit.intercept, 4),
        "r_squared": round(fit.r_squared, 4),
        "slope_se": round(fit.slope_se, 4),
        "slope_t": round(fit.slope_t, 4) if math.isfinite(fit.slope_t) else fit.slope_t,
        "slope_p": round(fit.slope_p, 6),
        "ci_low": round(fit.slope_ci_low, 4),
        "ci_high": round(fit.slope_ci_high, 4),
        "confidence": confidence,
        "verdict": verdict,
        "significant": fit.slope_p < 0.05,
        "interpretation": (
            f"a 1% price rise is associated with a {elasticity:.2f}% quantity change"
            + (
                "; a positive slope usually means price followed demand, "
                "not that customers love paying more"
                if elasticity >= 0
                else ""
            )
        ),
        "points": [{"price_cents": price, "quantity": quantity} for price, quantity in points],
    }


def invoice_price_points(
    db: Database,
    item_code: str,
    period_start: str | None = None,
    period_end: str | None = None,
) -> list[tuple[int, int]]:
    """Quantity sold per distinct unit price charged for one item."""
    item = get_item(db, item_code)
    start = v.parse_date(period_start, "period start").isoformat() if period_start else "0000-01-01"
    end = v.parse_date(period_end, "period end").isoformat() if period_end else "9999-12-31"
    if end < start:
        raise ValidationError("period end must not be before period start")
    rows = db.query(
        "SELECT il.unit_cents AS price_cents, SUM(il.quantity) AS quantity"
        " FROM invoice_lines il JOIN invoices i ON i.id = il.invoice_id"
        " WHERE il.item_id = ? AND i.status != 'void' AND i.issued_on IS NOT NULL"
        " AND i.issued_on BETWEEN ? AND ?"
        " GROUP BY il.unit_cents ORDER BY il.unit_cents",
        (item["id"], start, end),
    )
    return [(int(row["price_cents"]), int(row["quantity"])) for row in rows]


@mutation
def run_elasticity(
    db: Database,
    actor: str,
    code: str,
    points: list[tuple[int, int]],
    source: str = "supplied",
    item_code: str | None = None,
    confidence: float = 0.95,
) -> Row:
    code = v.require_code(code, "elasticity run code")
    ensure_new_code(db, "elasticity_runs", code, "elasticity run code")
    item_id = int(get_item(db, item_code)["id"]) if item_code else None
    result = fit_elasticity(points, confidence)
    cursor = db.execute(
        "INSERT INTO elasticity_runs (code, item_id, source, points_n, elasticity,"
        " intercept, r_squared, slope_se, slope_t, slope_p, ci_low, ci_high,"
        " verdict, actor, params, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            item_id,
            source,
            result["points_n"],
            result["elasticity"],
            result["intercept"],
            result["r_squared"],
            result["slope_se"],
            # A perfect fit has an infinite t; store a large finite
            # sentinel rather than a value JSON/SQLite cannot carry.
            result["slope_t"] if math.isfinite(float(result["slope_t"])) else 1e15,
            result["slope_p"],
            result["ci_low"],
            result["ci_high"],
            result["verdict"],
            actor,
            json.dumps({"confidence": confidence, "item": item_code}, sort_keys=True),
            utc_now(),
        ),
    )
    run_id = int(cursor.lastrowid or 0)
    for price_cents, quantity in points:
        db.execute(
            "INSERT INTO elasticity_points (run_id, price_cents, quantity) VALUES (?, ?, ?)",
            (run_id, price_cents, quantity),
        )
    db.audit(
        actor,
        "elasticity.run",
        "elasticity_run",
        run_id,
        {"code": code, "elasticity": result["elasticity"], "verdict": result["verdict"]},
    )
    return {
        **get_elasticity_run(db, code),
        "points": result["points"],
        "interpretation": result["interpretation"],
        "significant": result["significant"],
    }


def estimate_supplied(
    db: Database,
    actor: str,
    code: str | None,
    points_text: str,
    confidence: float = 0.95,
) -> Row:
    points = parse_price_points(points_text)
    if code:
        return run_elasticity(db, actor, code, points, "supplied", None, confidence)
    return {"source": "supplied", **fit_elasticity(points, confidence)}


def estimate_for_item(
    db: Database,
    actor: str,
    code: str | None,
    item_code: str,
    period_start: str | None = None,
    period_end: str | None = None,
    confidence: float = 0.95,
) -> Row:
    points = invoice_price_points(db, item_code, period_start, period_end)
    if code:
        return run_elasticity(db, actor, code, points, "invoice_lines", item_code, confidence)
    return {"source": "invoice_lines", "item_code": item_code, **fit_elasticity(points, confidence)}


def get_elasticity_run(db: Database, code: str) -> Row:
    row = fetch_by_code(
        db,
        "SELECT r.*, i.code AS item_code FROM elasticity_runs r"
        " LEFT JOIN items i ON i.id = r.item_id WHERE r.code = ?",
        code,
        "elasticity run",
        "elasticity run code",
    )
    row["params"] = json.loads(str(row["params"]))
    return row


def list_elasticity_runs(db: Database, limit: int = 500) -> list[Row]:
    rows = list_coded(db, "elasticity_runs", limit)
    for row in rows:
        row.pop("params", None)
    return rows


def predict_quantity(run: Row, price_cents: int) -> float:
    """Fitted quantity at a price: exp(intercept) * price^elasticity."""
    v.require_int(price_cents, "price cents", 1)
    return float(math.exp(float(run["intercept"])) * price_cents ** float(run["elasticity"]))


def price_scenarios(db: Database, code: str, prices_cents: list[int]) -> list[Row]:
    """Predicted quantity and revenue at candidate prices for a run."""
    run = get_elasticity_run(db, code)
    if not prices_cents:
        raise ValidationError("at least one candidate price is required")
    scenarios: list[dict[str, Any]] = []
    for price in prices_cents:
        quantity = predict_quantity(run, price)
        scenarios.append(
            {
                "price_cents": price,
                "predicted_quantity": round(quantity, 2),
                "predicted_revenue_cents": round(price * quantity),
            }
        )
    best = max(scenarios, key=lambda row: int(row["predicted_revenue_cents"]))
    for row in scenarios:
        row["revenue_maximising"] = row is best
    return scenarios
