"""Customer behaviour features and labels for churn/loss models.

One aggregated query extracts every customer's behaviour up to an
as-of date -- tenure, billing volume and trend, recency, payment
lateness, credit utilisation, contracted par. Labels are
current-state proxies, stated plainly: churn-positive is a closed
customer or one whose contracts have all ended with none active or
paused; churn-negative holds an active contract; everyone in
between (paused-only, draft-only, never contracted) is excluded
from training rather than forced into a class. Loss-positive has a
declared or written-off piece loss. Direct label components
(status, active-contract count) are deliberately not features.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.db import Database, Row

TARGETS = ("churn", "loss")
FEATURES = (
    "tenure_days",
    "invoices_issued",
    "avg_invoice_cents",
    "revenue_trend",
    "days_since_last_invoice",
    "overdue_share_percent",
    "avg_days_late",
    "utilisation_percent",
    "contract_count",
    "total_par",
)

_FEATURE_SQL = """
SELECT cu.id, cu.code, cu.status, cu.credit_limit_cents,
       substr(cu.created_at, 1, 10) AS created_on,
       ct.contract_count, ct.active_count, ct.paused_count, ct.ended_count,
       ct.first_contract_on, ct.total_par,
       inv.invoices_issued, inv.avg_invoice_cents, inv.last_issued_on,
       inv.recent_revenue_cents, inv.prior_revenue_cents,
       inv.overdue_count, inv.outstanding_cents,
       pay.late_count, pay.avg_days_late,
       COALESCE(loss.loss_count, 0) AS loss_count
FROM customers cu
LEFT JOIN (
    SELECT c.customer_id,
           COUNT(*) AS contract_count,
           SUM(c.status = 'active') AS active_count,
           SUM(c.status = 'paused') AS paused_count,
           SUM(c.status = 'ended') AS ended_count,
           MIN(c.starts_on) AS first_contract_on,
           COALESCE((SELECT SUM(cl.par_level) FROM contract_lines cl
                     JOIN contracts c2 ON c2.id = cl.contract_id
                     WHERE c2.customer_id = c.customer_id), 0) AS total_par
    FROM contracts c GROUP BY c.customer_id
) ct ON ct.customer_id = cu.id
LEFT JOIN (
    SELECT i.customer_id,
           COUNT(*) AS invoices_issued,
           AVG(i.total_cents) AS avg_invoice_cents,
           MAX(i.issued_on) AS last_issued_on,
           SUM(CASE WHEN i.issued_on > date(?, '-90 days')
                    THEN i.total_cents ELSE 0 END) AS recent_revenue_cents,
           SUM(CASE WHEN i.issued_on <= date(?, '-90 days')
                     AND i.issued_on > date(?, '-180 days')
                    THEN i.total_cents ELSE 0 END) AS prior_revenue_cents,
           SUM(i.status = 'overdue') AS overdue_count,
           SUM(CASE WHEN i.status IN ('issued', 'overdue')
                    THEN i.total_cents ELSE 0 END) AS outstanding_cents
    FROM invoices i
    WHERE i.issued_on IS NOT NULL AND i.issued_on <= ? AND i.status != 'void'
    GROUP BY i.customer_id
) inv ON inv.customer_id = cu.id
LEFT JOIN (
    SELECT i.customer_id,
           SUM(p.settled_on > i.due_on) AS late_count,
           AVG(julianday(p.settled_on) - julianday(i.due_on)) AS avg_days_late
    FROM invoices i
    JOIN (SELECT invoice_id, MAX(paid_on) AS settled_on
          FROM payments GROUP BY invoice_id) p ON p.invoice_id = i.id
    WHERE i.status = 'paid' AND i.due_on IS NOT NULL
    GROUP BY i.customer_id
) pay ON pay.customer_id = cu.id
LEFT JOIN (
    SELECT customer_id, COUNT(*) AS loss_count FROM piece_losses
    WHERE declared_on <= ? AND status IN ('declared', 'written_off')
    GROUP BY customer_id
) loss ON loss.customer_id = cu.id
ORDER BY cu.code
"""


def _label(row: Row, target: str) -> int | None:
    contracts = int(row["contract_count"] or 0)
    if target == "loss":
        if contracts == 0:
            return None
        return 1 if int(row["loss_count"]) > 0 else 0
    active = int(row["active_count"] or 0)
    paused = int(row["paused_count"] or 0)
    ended = int(row["ended_count"] or 0)
    if row["status"] == "closed" or (ended > 0 and active == 0 and paused == 0):
        return 1
    if active > 0:
        return 0
    return None


def extract_features(db: Database, as_of: str, target: str = "churn") -> list[Row]:
    """One row per customer: feature vector, label (or None), identity."""
    target = v.require_choice(target, TARGETS, "target")
    horizon = v.parse_date(as_of, "as-of date")
    stamp = horizon.isoformat()
    rows = db.query(_FEATURE_SQL, (stamp, stamp, stamp, stamp, stamp))
    extracted: list[Row] = []
    for row in rows:
        started = row["first_contract_on"] or row["created_on"]
        tenure = max(0, (horizon - date.fromisoformat(str(started)[:10])).days)
        issued = int(row["invoices_issued"] or 0)
        recent = int(row["recent_revenue_cents"] or 0)
        prior = int(row["prior_revenue_cents"] or 0)
        trend = max(-2.0, min(5.0, (recent - prior) / max(prior, 1)))
        last_issued = row["last_issued_on"]
        gap = (
            min(730, max(0, (horizon - date.fromisoformat(str(last_issued))).days))
            if last_issued
            else 730
        )
        overdue = int(row["overdue_count"] or 0) + int(row["late_count"] or 0)
        limit = int(row["credit_limit_cents"])
        utilisation = min(200.0, 100 * int(row["outstanding_cents"] or 0) / limit) if limit else 0.0
        features = {
            "tenure_days": float(tenure),
            "invoices_issued": float(issued),
            "avg_invoice_cents": float(row["avg_invoice_cents"] or 0),
            "revenue_trend": round(trend, 4),
            "days_since_last_invoice": float(gap),
            "overdue_share_percent": round(min(100.0, 100 * overdue / issued), 2)
            if issued
            else 0.0,
            "avg_days_late": round(float(row["avg_days_late"] or 0), 2),
            "utilisation_percent": round(utilisation, 2),
            "contract_count": float(int(row["contract_count"] or 0)),
            "total_par": float(int(row["total_par"] or 0)),
        }
        extracted.append(
            {
                "customer_id": int(row["id"]),
                "customer_code": row["code"],
                "status": row["status"],
                "label": _label(row, target),
                "features": features,
            }
        )
    return extracted
