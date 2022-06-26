"""Supplier scorecards: delivery, quality, price and payment conduct.

One row per supplier over a period, scored out of 100 from evidence the
system already holds: on-time receipts, rejected packs, price drift
against catalogue, and how promptly invoices were matched and paid.
Weights are stated in the output so a supplier can dispute the maths,
not the mystery. Suppliers with no activity score ``None`` rather than
a flattering hundred.
"""

from __future__ import annotations

from linenloop import purchasing_reports
from linenloop.db import Database, Row

WEIGHTS = {"delivery": 35, "quality": 35, "price": 20, "payment": 10}


def _band(score: float | None) -> str:
    if score is None:
        return "no activity"
    if score >= 90:
        return "preferred"
    if score >= 75:
        return "approved"
    if score >= 55:
        return "watch"
    return "review"


def scorecard(db: Database, period_start: str, period_end: str) -> list[Row]:
    lead = {str(r["supplier_code"]): r for r in purchasing_reports.lead_time_performance(db)}
    accuracy = {
        str(r["supplier_code"]): r
        for r in purchasing_reports.receipt_accuracy(db, period_start, period_end)
    }
    spend = {
        str(r["supplier_code"]): r
        for r in purchasing_reports.supplier_spend(db, period_start, period_end)
    }
    drift_rows = purchasing_reports.price_variance(db)
    drift: dict[str, list[float]] = {}
    for row in drift_rows:
        if row["drift_percent"] is not None:
            drift.setdefault(str(row["supplier_code"]), []).append(abs(float(row["drift_percent"])))
    suppliers = db.query("SELECT code, name, status FROM suppliers ORDER BY code")
    cards: list[Row] = []
    for supplier in suppliers:
        code = str(supplier["code"])
        delivery = lead.get(code)
        quality = accuracy.get(code)
        money = spend.get(code)
        if delivery is None and quality is None and money is None:
            cards.append(
                {
                    "supplier_code": code,
                    "supplier_name": supplier["name"],
                    "status": supplier["status"],
                    "score": None,
                    "band": _band(None),
                    "weights": WEIGHTS,
                }
            )
            continue
        on_time = float(delivery["on_time_percent"]) if delivery else 100.0
        rejection = float(quality["rejection_percent"]) if quality else 0.0
        mean_drift = sum(drift[code]) / len(drift[code]) if drift.get(code) else 0.0
        paid_share = (
            100.0 * int(money["paid_cents"]) / int(money["invoiced_cents"])
            if money and int(money["invoiced_cents"]) > 0
            else 100.0
        )
        components = {
            "delivery": round(WEIGHTS["delivery"] * on_time / 100, 2),
            "quality": round(WEIGHTS["quality"] * max(0.0, 100 - rejection * 4) / 100, 2),
            "price": round(WEIGHTS["price"] * max(0.0, 100 - mean_drift * 5) / 100, 2),
            "payment": round(WEIGHTS["payment"] * min(paid_share, 100) / 100, 2),
        }
        score = round(sum(components.values()), 2)
        cards.append(
            {
                "supplier_code": code,
                "supplier_name": supplier["name"],
                "status": supplier["status"],
                "on_time_percent": on_time,
                "rejection_percent": rejection,
                "mean_price_drift_percent": round(mean_drift, 2),
                "paid_share_percent": round(paid_share, 2),
                "components": components,
                "weights": WEIGHTS,
                "score": score,
                "band": _band(score),
            }
        )
    return sorted(cards, key=lambda row: (row["score"] is None, -(row["score"] or 0)))
