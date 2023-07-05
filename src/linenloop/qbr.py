"""QBR data pack assembly: one quarter, every angle, no cherry-picking.

The pack is assembled from the same measures the rest of the system
reports -- OTIF from service levels, cases, invoiced revenue and
credits, profitability contribution, latest health and churn
snapshots, onboarding state, whitespace gaps -- so the quarterly
review cannot tell a rosier story than the operational reports.
Actions are derived by stated rules from those numbers, each naming
the fact that triggered it.
"""

from __future__ import annotations

from typing import Any, cast

from linenloop import validation as v
from linenloop.billing import outstanding_cents
from linenloop.churn import assess_live
from linenloop.customers import get_customer
from linenloop.db import Database, Row
from linenloop.health_history import latest_snapshot
from linenloop.profitability import customer_profitability
from linenloop.service_levels import measure_otif
from linenloop.success_common import parse_quarter, previous_quarter
from linenloop.whitespace import customer_gaps


def _sum(db: Database, sql: str, params: tuple[object, ...]) -> int:
    row = db.query_one(sql, params)
    return int(row["total"]) if row and row["total"] is not None else 0


def _financial(db: Database, customer_id: int, start: str, end: str) -> Row:
    invoiced = _sum(
        db,
        "SELECT SUM(subtotal_cents) AS total FROM invoices WHERE customer_id = ?"
        " AND issued_on BETWEEN ? AND ? AND status != 'void'",
        (customer_id, start, end),
    )
    tax = _sum(
        db,
        "SELECT SUM(tax_cents) AS total FROM invoices WHERE customer_id = ?"
        " AND issued_on BETWEEN ? AND ? AND status != 'void'",
        (customer_id, start, end),
    )
    credits = _sum(
        db,
        "SELECT SUM(cn.amount_cents) AS total FROM credit_notes cn"
        " JOIN invoices i ON i.id = cn.invoice_id WHERE i.customer_id = ?"
        " AND cn.status = 'issued' AND substr(cn.created_at, 1, 10) BETWEEN ? AND ?",
        (customer_id, start, end),
    )
    collected = _sum(
        db,
        "SELECT SUM(p.amount_cents) AS total FROM payments p"
        " JOIN invoices i ON i.id = p.invoice_id WHERE i.customer_id = ?"
        " AND p.paid_on BETWEEN ? AND ?",
        (customer_id, start, end),
    )
    overdue = _sum(
        db,
        "SELECT SUM(total_cents) AS total FROM invoices"
        " WHERE customer_id = ? AND status = 'overdue'",
        (customer_id,),
    )
    service_credits = _sum(
        db,
        "SELECT SUM(credit_cents) AS total FROM service_credits WHERE customer_id = ?"
        " AND period_start >= ? AND period_end <= ? AND status != 'rejected'",
        (customer_id, start, end),
    )
    return {
        "invoiced_cents": invoiced,
        "tax_cents": tax,
        "credits_cents": credits,
        "net_revenue_cents": invoiced - credits,
        "collected_cents": collected,
        "outstanding_cents": outstanding_cents(db, customer_id),
        "overdue_cents": overdue,
        "service_credits_cents": service_credits,
    }


def _quality(db: Database, customer_id: int, start: str, end: str) -> Row:
    rows = db.query(
        "SELECT kind, severity, COUNT(*) AS cases,"
        " SUM(CASE WHEN status IN ('resolved', 'closed') THEN 1 ELSE 0 END) AS resolved"
        " FROM cases WHERE customer_id = ? AND substr(opened_at, 1, 10) BETWEEN ? AND ?"
        " GROUP BY kind, severity ORDER BY kind, severity",
        (customer_id, start, end),
    )
    open_cases = _sum(
        db,
        "SELECT COUNT(*) AS total FROM cases WHERE customer_id = ?"
        " AND status IN ('open', 'investigating', 'waiting_customer')",
        (customer_id,),
    )
    return {
        "cases_opened": sum(int(row["cases"]) for row in rows),
        "cases_resolved": sum(int(row["resolved"] or 0) for row in rows),
        "cases_still_open": open_cases,
        "by_kind_severity": rows,
    }


def _usage(db: Database, customer_id: int, start: str, end: str) -> Row:
    by_category = db.query(
        "SELECT i.category, SUM(dl.quantity_actual) AS pieces"
        " FROM delivery_lines dl JOIN deliveries d ON d.id = dl.delivery_id"
        " JOIN contracts c ON c.id = d.contract_id JOIN items i ON i.id = dl.item_id"
        " WHERE c.customer_id = ? AND dl.kind = 'deliver' AND d.status = 'delivered'"
        " AND d.scheduled_on BETWEEN ? AND ? GROUP BY i.category ORDER BY i.category",
        (customer_id, start, end),
    )
    contracts = db.query(
        "SELECT code, status, starts_on, ends_on, delivery_weekdays FROM contracts"
        " WHERE customer_id = ? AND status != 'ended' ORDER BY code",
        (customer_id,),
    )
    return {
        "pieces_by_category": [
            {"category": row["category"], "pieces": int(row["pieces"] or 0)} for row in by_category
        ],
        "pieces_delivered": sum(int(row["pieces"] or 0) for row in by_category),
        "contracts": contracts,
    }


def _actions(pack: dict[str, Any]) -> list[dict[str, str]]:
    actions: list[dict[str, str]] = []
    service = pack["service"]
    if service["otif_bps"] is not None and int(service["otif_bps"]) < 9500:
        actions.append(
            {
                "action": "agree an OTIF recovery plan with dates",
                "because": f"OTIF was {int(service['otif_bps']) / 100:.1f}% against a 95% floor",
            }
        )
    if pack["quality"]["cases_still_open"]:
        actions.append(
            {
                "action": "close or re-date every open case in the room",
                "because": f"{pack['quality']['cases_still_open']} case(s) still open",
            }
        )
    if pack["financial"]["overdue_cents"]:
        actions.append(
            {
                "action": "agree payment dates for overdue invoices",
                "because": f"{pack['financial']['overdue_cents']} cents overdue",
            }
        )
    churn = pack["churn"]
    if churn["band"] in ("high", "critical"):
        top = churn["factors"][0]["reason"] if churn["factors"] else "multiple factors"
        actions.append(
            {
                "action": "open a retention plan owned by the success manager",
                "because": f"churn risk is {churn['band']} ({churn['points']} points): {top}",
            }
        )
    health = pack["health"]
    if health and health["band"] in ("watch", "at_risk", "critical"):
        actions.append(
            {
                "action": "review the weakest health component together",
                "because": f"health {health['score']}/100 ({health['band']})",
            }
        )
    gaps = pack["whitespace"]["gaps"]
    if gaps:
        best = gaps[0]
        actions.append(
            {
                "action": f"propose {best['category']} ({best['kind'].replace('_', '-')})",
                "because": (
                    f"{best['peer_adoption_bps'] / 100:.0f}% of peers buy it;"
                    f" estimated {best['estimated_monthly_cents']} cents/month"
                ),
            }
        )
    for plan in pack["onboarding"]:
        if plan["status"] == "active":
            actions.append(
                {
                    "action": f"confirm go-live date for onboarding plan {plan['code']}",
                    "because": f"target go-live {plan['target_go_live_on']}",
                }
            )
    if not actions:
        actions.append(
            {
                "action": "confirm renewal horizon and reference consent",
                "because": "no service, quality or payment action triggered this quarter",
            }
        )
    return actions


def assemble_qbr(db: Database, customer_code: str, quarter: str) -> dict[str, Any]:
    """The full QBR data pack for one customer and quarter."""
    label, start, end = parse_quarter(quarter)
    customer = get_customer(db, customer_code)
    cid = int(customer["id"])
    prior_label, prior_start, prior_end = previous_quarter(label)
    service = measure_otif(db, start.isoformat(), end.isoformat(), customer_code)
    prior_service = measure_otif(db, prior_start.isoformat(), prior_end.isoformat(), customer_code)
    financial = _financial(db, cid, start.isoformat(), end.isoformat())
    prior_financial = _financial(db, cid, prior_start.isoformat(), prior_end.isoformat())
    profit = next(
        (
            row
            for row in customer_profitability(db, start.isoformat(), end.isoformat())
            if row["customer_code"] == customer_code
        ),
        None,
    )
    snapshot = latest_snapshot(db, customer_code)
    onboarding = db.query(
        "SELECT code, status, starts_on, target_go_live_on FROM onboarding_plans"
        " WHERE customer_id = ? ORDER BY starts_on, code",
        (cid,),
    )
    visits = db.query(
        "SELECT rv.code, rv.status, rv.scheduled_on, rv.feedback_score, rv.outcome"
        " FROM reference_visits rv JOIN reference_customers rc ON rc.id = rv.reference_id"
        " WHERE rc.customer_id = ? AND rv.requested_on BETWEEN ? AND ? ORDER BY rv.code",
        (cid, start.isoformat(), end.isoformat()),
    )
    pack: dict[str, Any] = {
        "kind": "qbr_pack",
        "title": f"Quarterly business review {customer['name']} {label}",
        "customer": {
            "code": customer["code"],
            "name": customer["name"],
            "kind": customer["kind"],
            "email": customer["email"],
            "address": customer["address"],
            "status": customer["status"],
        },
        "quarter": label,
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "service": service,
        "quality": _quality(db, cid, start.isoformat(), end.isoformat()),
        "financial": financial,
        "profitability": profit,
        "usage": _usage(db, cid, start.isoformat(), end.isoformat()),
        "health": (
            {
                "snapshot_code": snapshot["code"],
                "score": snapshot["score"],
                "band": snapshot["band"],
                "period_end": snapshot["period_end"],
            }
            if snapshot
            else None
        ),
        "churn": assess_live(db, customer_code, end.isoformat()),
        "onboarding": onboarding,
        "reference_visits": visits,
        "whitespace": customer_gaps(db, customer_code),
        "prior_quarter": {
            "quarter": prior_label,
            "otif_bps": prior_service["otif_bps"],
            "deliveries": prior_service["deliveries"],
            "net_revenue_cents": prior_financial["net_revenue_cents"],
        },
        "comparison": {
            "otif_bps_delta": (
                cast(int, service["otif_bps"]) - cast(int, prior_service["otif_bps"])
                if service["otif_bps"] is not None and prior_service["otif_bps"] is not None
                else None
            ),
            "net_revenue_delta_cents": (
                financial["net_revenue_cents"] - prior_financial["net_revenue_cents"]
            ),
        },
    }
    pack["actions"] = _actions(pack)
    v.require_text(label, "quarter")
    return pack
