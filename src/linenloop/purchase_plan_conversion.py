"""Purchase-plan conversion: approved lines become draft orders.

Split from purchase_plans at the ordering seam: generation and
approval decide what should be bought, this module turns that
decision into ordinary purchase orders (one per supplier, through
the existing PO functions so the usual approval chain applies),
cancels plans that have not converted, and reports approved lines
whose order-by date has passed unconverted.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.purchase_orders import add_po_line, create_purchase_order
from linenloop.purchase_plans import _LINE_SELECT, _TRANSITIONS, get_plan, plan_lines
from linenloop.records import check_transition


@mutation
def convert_plan(
    db: Database,
    actor: str,
    code: str,
    order_code_prefix: str,
    ordered_on: str | None = None,
) -> Row:
    """Draft one purchase order per supplier from approved plan lines.

    Lines without a supplier stay approved and are counted as skipped
    in the result; the plan only becomes ``converted`` when every
    approved line has an order. Draft orders still need the usual PO
    approval by a second person before they can be sent.
    """
    plan = get_plan(db, code)
    if plan["status"] != "approved":
        raise StateError(f"plan {code} is {plan['status']}; only approved plans convert")
    prefix = v.require_code(order_code_prefix, "order code prefix")
    lines = [row for row in plan_lines(db, code, "approved") if int(row["packs"]) > 0]
    orderable = [row for row in lines if row["supplier_id"]]
    if not orderable:
        raise ConflictError(f"plan {code} has no approved lines with a supplier to convert")
    by_supplier: dict[str, list[Row]] = {}
    for row in orderable:
        by_supplier.setdefault(str(row["supplier_code"]), []).append(row)
    drafted: list[Row] = []
    for index, supplier_code in enumerate(sorted(by_supplier), start=1):
        order_code = f"{prefix}-{index}"
        order = create_purchase_order(
            db,
            actor,
            order_code,
            supplier_code,
            plant_code=plan["plant_code"],
            ordered_on=ordered_on,
            notes=f"converted from purchase plan {code}",
        )
        for row in by_supplier[supplier_code]:
            add_po_line(db, actor, order_code, str(row["sku"]), int(row["packs"]))
            db.execute(
                "UPDATE purchase_plan_lines SET status = 'converted',"
                " purchase_order_id = ? WHERE id = ?",
                (order["id"], row["id"]),
            )
        drafted.append(
            {
                "purchase_order_code": order_code,
                "supplier_code": supplier_code,
                "lines": len(by_supplier[supplier_code]),
                "estimated_cost_cents": sum(
                    int(row["estimated_cost_cents"]) for row in by_supplier[supplier_code]
                ),
            }
        )
    remaining = db.query_one(
        "SELECT COUNT(*) AS n FROM purchase_plan_lines WHERE plan_id = ? AND status = 'approved'",
        (plan["id"],),
    )
    skipped = int(remaining["n"]) if remaining else 0
    if skipped == 0:
        db.execute("UPDATE purchase_plans SET status = 'converted' WHERE id = ?", (plan["id"],))
    db.audit(
        actor,
        "purchase_plan.convert",
        "purchase_plan",
        int(plan["id"]),
        {"orders": len(drafted), "skipped_lines": skipped},
    )
    return {**get_plan(db, code), "drafted_orders": drafted, "skipped_lines": skipped}


@mutation
def cancel_plan(db: Database, actor: str, code: str, reason: str = "") -> Row:
    plan = get_plan(db, code)
    check_transition(str(plan["status"]), "cancelled", _TRANSITIONS, "purchase plan", code)
    converted = db.query_one(
        "SELECT COUNT(*) AS n FROM purchase_plan_lines WHERE plan_id = ? AND status = 'converted'",
        (plan["id"],),
    )
    if converted and int(converted["n"]) > 0:
        raise ConflictError(
            f"plan {code} has {converted['n']} converted line(s); it cannot be cancelled"
        )
    db.execute(
        "UPDATE purchase_plans SET status = 'cancelled', notes = ? WHERE id = ?",
        (v.optional_text(reason, "reason") or plan["notes"], plan["id"]),
    )
    db.audit(actor, "purchase_plan.cancel", "purchase_plan", int(plan["id"]), {"code": code})
    return get_plan(db, code)


def overdue_plan_lines(db: Database, as_of: str) -> list[Row]:
    """Approved lines whose order-by date has passed unconverted."""
    on = v.parse_date(as_of, "as-of date")
    rows = db.query(
        f"{_LINE_SELECT} JOIN purchase_plans pp ON pp.id = l.plan_id"
        " WHERE l.status = 'approved' AND l.order_by_on < ?"
        " ORDER BY l.order_by_on, c.code",
        (on.isoformat(),),
    )
    # _LINE_SELECT has no plan code; fetch codes for the plans present
    # in one query rather than one per line.
    codes = {
        int(row["id"]): str(row["code"])
        for row in db.query(
            "SELECT id, code FROM purchase_plans WHERE id IN"
            " (SELECT plan_id FROM purchase_plan_lines WHERE status = 'approved')"
        )
    }
    return [
        {
            **row,
            "plan_code": codes.get(int(row["plan_id"]), ""),
            "days_overdue": (on - v.parse_date(str(row["order_by_on"]))).days,
        }
        for row in rows
    ]
