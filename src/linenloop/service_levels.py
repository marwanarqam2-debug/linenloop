"""Service levels: OTIF measurement and service credits.

OTIF -- on time, in full -- is measured per delivery from records the
plant already keeps: a delivery is on time when it completed on its
scheduled date (completion date is the audit-stamped delivery event;
where that is absent the scheduled date is taken at face value and
the measure says so), and in full when every deliver line's actual
met its plan. Credits price the shortfall against the period's
invoiced base at a contracted rate per point, capped, and need a
second person's approval before they become a credit note.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.contracts import get_contract
from linenloop.customers import get_customer
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.receivables import issue_credit_note
from linenloop.records import ensure_new_code, fetch_by_code

_SELECT = (
    "SELECT s.*, cu.code AS customer_code, c.code AS contract_code"
    " FROM service_levels s"
    " LEFT JOIN customers cu ON cu.id = s.customer_id"
    " LEFT JOIN contracts c ON c.id = s.contract_id"
)


@mutation
def add_service_level(
    db: Database,
    actor: str,
    code: str,
    customer_code: str | None = None,
    contract_code: str | None = None,
    otif_target_bps: int = 9500,
    credit_bps_per_point: int = 100,
    credit_cap_bps: int = 1000,
) -> Row:
    code = v.require_code(code, "service level code")
    ensure_new_code(db, "service_levels", code, "service level")
    v.require_int(otif_target_bps, "OTIF target bps", 1, 10000)
    v.require_int(credit_bps_per_point, "credit bps per point", 0, 10000)
    v.require_int(credit_cap_bps, "credit cap bps", 0, 10000)
    customer_id = contract_id = None
    if contract_code:
        contract = get_contract(db, contract_code)
        contract_id = int(contract["id"])
        customer_id = int(contract["customer_id"])
        if customer_code and str(contract["customer_code"]) != customer_code:
            raise ConflictError(
                f"contract {contract_code} belongs to {contract['customer_code']},"
                f" not {customer_code}"
            )
    elif customer_code:
        customer_id = int(get_customer(db, customer_code)["id"])
    else:
        raise StateError("a service level names a customer or a contract")
    cursor = db.execute(
        "INSERT INTO service_levels (code, customer_id, contract_id, otif_target_bps,"
        " credit_bps_per_point, credit_cap_bps, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            customer_id,
            contract_id,
            otif_target_bps,
            credit_bps_per_point,
            credit_cap_bps,
            utc_now(),
        ),
    )
    db.audit(
        actor, "service_level.add", "service_level", int(cursor.lastrowid or 0), {"code": code}
    )
    return get_service_level(db, code)


def get_service_level(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, _SELECT + " WHERE s.code = ?", code, "service level", "service level code"
    )


def list_service_levels(db: Database, limit: int = 500) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    return db.query(_SELECT + " ORDER BY s.code LIMIT ?", (limit,))


def measure_otif(
    db: Database,
    period_start: str,
    period_end: str,
    customer_code: str | None = None,
    contract_code: str | None = None,
) -> dict[str, object]:
    """OTIF over completed deliveries in a period.

    Returns counts, not just a percentage: a 100% OTIF over two
    deliveries and over two hundred are different promises kept.
    ``otif_bps`` is None when nothing completed -- no data is not
    perfect service.
    """
    start, end = v.parse_period(period_start, period_end)
    customer_id = int(get_customer(db, customer_code)["id"]) if customer_code else None
    contract_id = int(get_contract(db, contract_code)["id"]) if contract_code else None
    rows = db.query(
        "SELECT d.id, d.code, d.scheduled_on,"
        " (SELECT substr(a.created_at, 1, 10) FROM audit_log a"
        "   WHERE a.entity = 'delivery' AND a.entity_id = d.id"
        "     AND a.action = 'delivery.status'"
        '     AND a.detail LIKE \'%"to": "delivered"%\''
        "   ORDER BY a.id DESC LIMIT 1) AS completed_on,"
        " EXISTS (SELECT 1 FROM delivery_lines dl WHERE dl.delivery_id = d.id"
        "   AND dl.kind = 'deliver'"
        "   AND COALESCE(dl.quantity_actual, 0) < dl.quantity_planned) AS short,"
        " COALESCE((SELECT SUM(dl.quantity_planned) FROM delivery_lines dl"
        "   WHERE dl.delivery_id = d.id AND dl.kind = 'deliver'), 0) AS planned_pieces,"
        " COALESCE((SELECT SUM(COALESCE(dl.quantity_actual, 0)) FROM delivery_lines dl"
        "   WHERE dl.delivery_id = d.id AND dl.kind = 'deliver'), 0) AS delivered_pieces"
        " FROM deliveries d JOIN contracts c ON c.id = d.contract_id"
        " WHERE d.status = 'delivered' AND d.scheduled_on BETWEEN ? AND ?"
        " AND (? IS NULL OR c.customer_id = ?) AND (? IS NULL OR d.contract_id = ?)"
        " ORDER BY d.scheduled_on, d.code",
        (start.isoformat(), end.isoformat(), customer_id, customer_id, contract_id, contract_id),
    )
    total = len(rows)
    on_time = sum(
        1
        for row in rows
        if row["completed_on"] is None or str(row["completed_on"]) <= str(row["scheduled_on"])
    )
    in_full = sum(1 for row in rows if not int(row["short"]))
    otif = sum(
        1
        for row in rows
        if not int(row["short"])
        and (row["completed_on"] is None or str(row["completed_on"]) <= str(row["scheduled_on"]))
    )
    planned = sum(int(row["planned_pieces"]) for row in rows)
    delivered = sum(int(row["delivered_pieces"]) for row in rows)

    def bps(numerator: int, denominator: int) -> int | None:
        return round(10000 * numerator / denominator) if denominator else None

    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "deliveries": total,
        "on_time": on_time,
        "in_full": in_full,
        "otif": otif,
        "on_time_bps": bps(on_time, total),
        "in_full_bps": bps(in_full, total),
        "otif_bps": bps(otif, total),
        "planned_pieces": planned,
        "delivered_pieces": delivered,
        "fill_rate_bps": bps(delivered, planned),
        "short_deliveries": [row["code"] for row in rows if int(row["short"])],
        "late_deliveries": [
            row["code"]
            for row in rows
            if row["completed_on"] is not None
            and str(row["completed_on"]) > str(row["scheduled_on"])
        ],
    }


def otif_by_customer(db: Database, period_start: str, period_end: str) -> list[Row]:
    start, end = v.parse_period(period_start, period_end)
    return db.query(
        "SELECT cu.code AS customer_code, COUNT(DISTINCT d.id) AS deliveries,"
        " SUM(CASE WHEN NOT EXISTS (SELECT 1 FROM delivery_lines dl"
        "   WHERE dl.delivery_id = d.id AND dl.kind = 'deliver'"
        "   AND COALESCE(dl.quantity_actual, 0) < dl.quantity_planned)"
        "  THEN 1 ELSE 0 END) AS in_full"
        " FROM deliveries d JOIN contracts c ON c.id = d.contract_id"
        " JOIN customers cu ON cu.id = c.customer_id"
        " WHERE d.status = 'delivered' AND d.scheduled_on BETWEEN ? AND ?"
        " GROUP BY cu.code ORDER BY cu.code",
        (start.isoformat(), end.isoformat()),
    )


@mutation
def assess_service_credit(
    db: Database,
    actor: str,
    code: str,
    service_level_code: str,
    period_start: str,
    period_end: str,
) -> Row:
    """Price one period's OTIF shortfall as a proposed credit.

    The base is what the customer was invoiced in the period; the
    credit is points below target times the contracted rate, capped.
    Meeting the target proposes a zero credit, recorded as such --
    the assessment happened and the answer was nothing owed.
    """
    code = v.require_code(code, "service credit code")
    ensure_new_code(db, "service_credits", code, "service credit")
    level = get_service_level(db, service_level_code)
    if level["status"] != "active":
        raise StateError(f"service level {service_level_code} is {level['status']}")
    start, end = v.parse_period(period_start, period_end)
    existing = db.query_one(
        "SELECT code FROM service_credits WHERE service_level_id = ?"
        " AND period_start = ? AND period_end = ?",
        (level["id"], start.isoformat(), end.isoformat()),
    )
    if existing:
        raise ConflictError(
            f"period already assessed as {existing['code']} for {service_level_code}"
        )
    measure = measure_otif(
        db,
        period_start,
        period_end,
        customer_code=str(level["customer_code"]) if level["customer_code"] else None,
        contract_code=str(level["contract_code"]) if level["contract_code"] else None,
    )
    if measure["otif_bps"] is None:
        raise StateError("no completed deliveries in the period; nothing to assess")
    otif_value = measure["otif_bps"]
    otif_bps = otif_value if isinstance(otif_value, int) else 0
    target = int(level["otif_target_bps"])
    base_row = db.query_one(
        "SELECT COALESCE(SUM(total_cents), 0) AS total FROM invoices"
        " WHERE customer_id = ? AND status != 'void'"
        " AND period_start >= ? AND period_end <= ?",
        (level["customer_id"], start.isoformat(), end.isoformat()),
    )
    base = int(base_row["total"]) if base_row else 0
    shortfall_points = max(0, target - otif_bps) / 100.0
    credit_bps = min(
        int(level["credit_cap_bps"]),
        round(shortfall_points * int(level["credit_bps_per_point"])),
    )
    credit_cents = base * credit_bps // 10000
    cursor = db.execute(
        "INSERT INTO service_credits (code, service_level_id, customer_id, period_start,"
        " period_end, otif_bps, target_bps, base_cents, credit_cents, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            level["id"],
            level["customer_id"],
            start.isoformat(),
            end.isoformat(),
            otif_bps,
            target,
            base,
            credit_cents,
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "service_credit.assess",
        "service_credit",
        int(cursor.lastrowid or 0),
        {"code": code, "credit_cents": credit_cents},
    )
    return get_service_credit(db, code)


_CREDIT_SELECT = (
    "SELECT sc.*, cu.code AS customer_code, s.code AS service_level_code"
    " FROM service_credits sc JOIN customers cu ON cu.id = sc.customer_id"
    " JOIN service_levels s ON s.id = sc.service_level_id"
)


def get_service_credit(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, _CREDIT_SELECT + " WHERE sc.code = ?", code, "service credit", "service credit code"
    )


def list_service_credits(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    if status is not None:
        status = v.require_choice(status, ("proposed", "approved", "applied", "rejected"), "status")
    v.require_int(limit, "limit", 1, 10000)
    return db.query(
        _CREDIT_SELECT + " WHERE (? IS NULL OR sc.status = ?)"
        " ORDER BY sc.period_start, sc.code LIMIT ?",
        (status, status, limit),
    )


@mutation
def approve_service_credit(db: Database, actor: str, code: str) -> Row:
    credit = get_service_credit(db, code)
    if credit["status"] != "proposed":
        raise StateError(f"service credit {code} is {credit['status']}, not proposed")
    if actor == credit["actor"]:
        raise StateError("the assessor cannot approve their own service credit")
    db.execute(
        "UPDATE service_credits SET status = 'approved', approved_by = ? WHERE id = ?",
        (actor, credit["id"]),
    )
    db.audit(actor, "service_credit.approve", "service_credit", int(credit["id"]), {"code": code})
    return get_service_credit(db, code)


@mutation
def apply_service_credit(
    db: Database, actor: str, code: str, invoice_code: str, credit_note_code: str
) -> Row:
    """Turn an approved credit into a credit note on an invoice."""
    credit = get_service_credit(db, code)
    if credit["status"] != "approved":
        raise StateError(f"service credit {code} is {credit['status']}, not approved")
    if int(credit["credit_cents"]) <= 0:
        raise StateError(f"service credit {code} is zero; nothing to apply")
    note = issue_credit_note(
        db,
        actor,
        credit_note_code,
        invoice_code,
        int(credit["credit_cents"]),
        f"service credit {code}: OTIF {credit['otif_bps']} bps vs target"
        f" {credit['target_bps']} bps",
    )
    db.execute(
        "UPDATE service_credits SET status = 'applied', credit_note_code = ? WHERE id = ?",
        (str(note["code"]), credit["id"]),
    )
    db.audit(
        actor,
        "service_credit.apply",
        "service_credit",
        int(credit["id"]),
        {"code": code, "credit_note": credit_note_code},
    )
    return get_service_credit(db, code)
