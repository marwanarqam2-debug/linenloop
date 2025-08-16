"""Site charges apportioned across trades, and the round overview.

A site charge is one period's laundry-and-welfare bill for a site,
apportioned across its active crews by headcount. Apportionment is
largest-remainder exact for both cents and basis-point shares, so
crew lines sum to the charge and shares to 10000 -- a trade is
never billed a cent the site was not. The allocator may not be the
charge's creator. The overview counts what needs an operator's eye
today and states ``ready`` false exactly when something is overdue
or non-compliant, so the CLI negative exit needs no re-derivation.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.construction_common import (
    audit_row,
    create_row,
    fetch_coded,
    insert_child_row,
    require_cents,
    require_segregated,
    stamp,
)
from linenloop.construction_sites import get_site
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError
from linenloop.tenders_common import allocate_exact

_SELECT = (
    "SELECT x.*, s.code AS site_code FROM construction_site_charges x"
    " JOIN construction_sites s ON s.id = x.site_id"
)


@mutation
def add_site_charge(
    db: Database,
    actor: str,
    code: str,
    site_code: str,
    period_start: str,
    period_end: str,
    total_cents: int,
    *,
    description: str = "",
) -> Row:
    code = v.require_code(code, "site charge code")
    start, end = v.parse_period(period_start, period_end)
    site = get_site(db, site_code)
    create_row(
        db,
        actor,
        "construction_site_charges",
        "construction_site_charge",
        "site charge",
        {
            "code": code,
            "site_id": int(site["id"]),
            "period_start": start.isoformat(),
            "period_end": end.isoformat(),
            "description": v.optional_text(description, "charge description"),
            "total_cents": require_cents(total_cents, "total cents", 1),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_site_charge(db, code)


def get_site_charge(db: Database, code: str) -> Row:
    charge = fetch_coded(db, _SELECT, code, "site charge")
    charge["allocations"] = db.query(
        "SELECT a.*, c.code AS crew_code, c.trade AS trade"
        " FROM construction_cost_allocations a"
        " JOIN construction_crews c ON c.id = a.crew_id"
        " WHERE a.charge_id = ? ORDER BY c.code",
        (charge["id"],),
    )
    return charge


@mutation
def allocate_site_charge(db: Database, actor: str, code: str, on: str) -> Row:
    day = v.parse_date(on, "allocation date")
    charge = fetch_coded(db, _SELECT, code, "site charge")
    if str(charge["status"]) != "draft":
        raise StateError(f"site charge {code} is {charge['status']}; only a draft allocates")
    require_segregated(actor, str(charge["created_by"]), what="allocate")
    crews = db.query(
        "SELECT id, code, headcount FROM construction_crews"
        " WHERE site_id = ? AND status = 'active' AND headcount > 0 ORDER BY code",
        (charge["site_id"],),
    )
    if not crews:
        raise StateError(
            f"construction site {charge['site_code']} has no active crews to allocate across"
        )
    drivers = [(str(crew["code"]), int(crew["headcount"])) for crew in crews]
    total = int(charge["total_cents"])
    amounts = allocate_exact(total, drivers)
    shares = allocate_exact(10000, drivers)
    for crew in crews:
        crew_code = str(crew["code"])
        insert_child_row(
            db,
            "construction_cost_allocations",
            {
                "charge_id": int(charge["id"]),
                "crew_id": int(crew["id"]),
                "headcount": int(crew["headcount"]),
                "share_bps": shares[crew_code],
                "amount_cents": amounts[crew_code],
            },
        )
    db.execute(
        "UPDATE construction_site_charges SET status = 'allocated',"
        " allocated_cents = ?, allocated_by = ?, allocated_on = ? WHERE id = ?",
        (total, actor, day.isoformat(), charge["id"]),
    )
    audit_row(
        db,
        actor,
        "construction_site_charge.allocate",
        "construction_site_charge",
        int(charge["id"]),
        {"code": code, "total_cents": total, "crews": len(crews)},
    )
    return get_site_charge(db, code)


def construction_overview(db: Database, as_of: str) -> Row:
    """Readiness digest in one aggregate query; no per-table fan-out."""
    day = v.parse_date(as_of, "as of date").isoformat()
    row = db.query_one(
        "SELECT"
        " (SELECT COUNT(*) FROM construction_sites WHERE status = 'active')"
        "  AS active_sites,"
        " (SELECT COUNT(*) FROM construction_workers WHERE status = 'active')"
        "  AS active_workers,"
        " (SELECT COUNT(*) FROM construction_garment_issues"
        "  WHERE status IN ('issued', 'partial')) AS open_issues,"
        " (SELECT COUNT(*) FROM construction_garment_issues"
        "  WHERE status IN ('issued', 'partial') AND due_on < ?)"
        "  AS overdue_exchanges,"
        " (SELECT COUNT(*) FROM construction_hire_contracts"
        "  WHERE status = 'on_hire') AS on_hire,"
        " (SELECT COUNT(*) FROM construction_hire_contracts"
        "  WHERE status = 'on_hire' AND due_on < ?) AS overdue_hire,"
        " (SELECT COUNT(*) FROM construction_hire_contracts"
        "  WHERE status = 'returned') AS hire_awaiting_settlement,"
        " (SELECT COUNT(*) FROM construction_sub_batches"
        "  WHERE status IN ('sent', 'returned', 'checked')) AS batches_in_flight,"
        " (SELECT COUNT(*) FROM construction_welfare_units"
        "  WHERE status = 'active' AND next_service_on < ?)"
        "  AS welfare_overdue,"
        " (SELECT COUNT(*) FROM construction_workers w"
        "  WHERE w.status = 'active' AND NOT EXISTS ("
        "   SELECT 1 FROM construction_ppe_checks pc"
        "   WHERE pc.worker_id = w.id AND pc.checked_on <= ?"
        "   AND pc.result = 'pass' AND pc.expires_on >= ?"
        "   AND pc.id = (SELECT id FROM construction_ppe_checks"
        "    WHERE worker_id = w.id AND checked_on <= ?"
        "    ORDER BY checked_on DESC, id DESC LIMIT 1)))"
        "  AS ppe_noncompliant",
        (day, day, day, day, day, day),
    )
    result: Row = {key: int(value or 0) for key, value in (row or {}).items()}
    result["as_of"] = day
    result["ready"] = (
        result.get("overdue_exchanges", 0) == 0
        and result.get("overdue_hire", 0) == 0
        and result.get("welfare_overdue", 0) == 0
        and result.get("ppe_noncompliant", 0) == 0
    )
    return result
