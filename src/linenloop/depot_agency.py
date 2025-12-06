"""Agency onboarding garment kits and their charges.

A kit is the standard bundle for one agency and role at one depot:
lines derive its charge and replacement total, a deposit is held
against it, and stock says how many kits exist -- an issue beyond
stock is refused. Return counts garments back; missing garments
charge their pro-rata share of the replacement total, rounded
once, the deposit is applied against charge plus missing charge,
and refund and balance fall out of one identity. Closing is
second-person and refuses a balance still owing unless waived in
the same breath, so no debt evaporates by filing.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.depot_common import (
    ROLE_KINDS,
    agency_code,
    garment_code,
    insert_child_row,
    require_cents,
    require_count,
    require_second_person,
    round_div,
    stamp,
    worker_code,
)
from linenloop.depot_sites import require_active_depot
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_child_rows,
    list_select,
    move_status,
    require_active_row,
)

KIT_STATUSES = ("draft", "active", "suspended", "retired")
_KIT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
AGENCY_ISSUE_STATUSES = ("issued", "returned", "closed")

_KIT_SELECT = (
    "SELECT x.*, d.code AS depot_code FROM depot_agency_kits x"
    " JOIN depot_sites d ON d.id = x.depot_id"
)
_ISSUE_SELECT = (
    "SELECT x.*, k.code AS kit_code, d.code AS depot_code"
    " FROM depot_agency_issues x"
    " JOIN depot_agency_kits k ON k.id = x.kit_id"
    " JOIN depot_sites d ON d.id = k.depot_id"
)


@mutation
def add_kit(
    db: Database,
    actor: str,
    code: str,
    depot_code: str,
    agency: str,
    role_kind: str,
    name: str,
    stock_count: int = 0,
    deposit_cents: int = 0,
) -> Row:
    depot = require_active_depot(db, depot_code)
    create_coded(
        db,
        actor,
        "depot_agency_kits",
        "depot_agency_kit",
        "agency kit",
        {
            "code": v.require_code(code, "agency kit code"),
            "depot_id": int(depot["id"]),
            "agency_code": agency_code(agency),
            "role_kind": v.require_choice(role_kind, ROLE_KINDS, "role kind"),
            "name": v.require_text(name, "kit name"),
            "stock_count": require_count(stock_count, "kit stock count"),
            "deposit_cents": require_cents(deposit_cents, "deposit cents"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_kit(db, code)


def kit_row(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _KIT_SELECT, code, "agency kit")


def kits_out(db: Database, kit_id: int) -> int:
    row = db.query_one(
        "SELECT COUNT(*) AS n FROM depot_agency_issues WHERE kit_id = ? AND status = 'issued'",
        (kit_id,),
    )
    return int(row["n"]) if row else 0


def get_kit(db: Database, code: str) -> Row:
    kit = kit_row(db, code)
    kit["lines"] = list_child_rows(db, "depot_agency_kit_lines", "kit_id", int(kit["id"]), 500)
    kit["kits_out"] = kits_out(db, int(kit["id"]))
    kit["kits_available"] = int(kit["stock_count"]) - int(kit["kits_out"])
    return kit


@mutation
def add_kit_line(
    db: Database,
    actor: str,
    kit_code: str,
    garment: str,
    garment_name: str,
    qty: int,
    unit_charge_cents: int = 0,
    replacement_unit_cents: int = 0,
) -> Row:
    garment = garment_code(garment)
    quantity = require_count(qty, "garment quantity", 1, 20)
    unit_charge = require_cents(unit_charge_cents, "unit charge cents")
    replacement = require_cents(replacement_unit_cents, "replacement unit cents")
    kit = kit_row(db, kit_code)
    if kit["status"] != "draft":
        raise StateError(f"agency kit {kit_code} is {kit['status']}; lines need a draft kit")
    if db.query_one(
        "SELECT id FROM depot_agency_kit_lines WHERE kit_id = ? AND garment_code = ?",
        (kit["id"], garment),
    ):
        raise ConflictError(f"agency kit {kit_code} already carries garment {garment}")
    insert_child_row(
        db,
        "depot_agency_kit_lines",
        {
            "kit_id": int(kit["id"]),
            "garment_code": garment,
            "garment_name": v.require_text(garment_name, "garment name"),
            "qty": quantity,
            "unit_charge_cents": unit_charge,
            "replacement_unit_cents": replacement,
        },
    )
    db.execute(
        "UPDATE depot_agency_kits SET garments_per_kit = garments_per_kit + ?,"
        " kit_charge_cents = kit_charge_cents + ?,"
        " replacement_total_cents = replacement_total_cents + ? WHERE id = ?",
        (quantity, quantity * unit_charge, quantity * replacement, kit["id"]),
    )
    audit_row(
        db,
        actor,
        "depot_agency_kit.line_add",
        "depot_agency_kit",
        int(kit["id"]),
        {"code": kit_code, "garment_code": garment, "qty": quantity},
    )
    return get_kit(db, kit_code)


@mutation
def set_kit_status(db: Database, actor: str, code: str, status: str) -> Row:
    kit = kit_row(db, code)
    target = status.strip().lower()
    if target == "active":
        if int(kit["garments_per_kit"]) == 0:
            raise StateError(f"agency kit {code} has no garment lines; there is no kit to issue")
        if int(kit["stock_count"]) == 0:
            raise StateError(f"agency kit {code} holds no stock; activation needs a kit on hand")
    if target == "retired" and kits_out(db, int(kit["id"])):
        raise ConflictError(f"agency kit {code} still has kits out; retire it when they return")
    move_status(
        db,
        actor,
        "depot_agency_kits",
        "depot_agency_kit",
        "agency kit",
        kit,
        status,
        _KIT_TRANSITIONS,
    )
    return get_kit(db, code)


@mutation
def issue_kit(
    db: Database,
    actor: str,
    code: str,
    kit_code: str,
    worker: str,
    worker_name: str,
    starts_on: str,
    ends_on: str,
) -> Row:
    worker = worker_code(worker)
    starts = v.parse_date(starts_on, "starts on")
    ends = v.parse_date(ends_on, "ends on")
    if ends < starts:
        raise ValidationError("agency assignment ends before it starts")
    kit = kit_row(db, kit_code)
    require_active_row(kit, "agency kit", kit_code)
    if kits_out(db, int(kit["id"])) >= int(kit["stock_count"]):
        raise ConflictError(
            f"agency kit {kit_code} has all {kit['stock_count']} kit(s) out;"
            " none is on the shelf to issue"
        )
    live = db.query_one(
        "SELECT code FROM depot_agency_issues WHERE kit_id = ? AND worker_code = ?"
        " AND status = 'issued'",
        (kit["id"], worker),
    )
    if live:
        raise ConflictError(
            f"worker {worker} already holds live agency issue {live['code']} from kit {kit_code}"
        )
    create_coded(
        db,
        actor,
        "depot_agency_issues",
        "depot_agency_issue",
        "agency issue",
        {
            "code": v.require_code(code, "agency issue code"),
            "kit_id": int(kit["id"]),
            "worker_code": worker,
            "worker_name": v.require_text(worker_name, "worker name"),
            "agency_code": str(kit["agency_code"]),
            "starts_on": starts.isoformat(),
            "ends_on": ends.isoformat(),
            "charge_cents": int(kit["kit_charge_cents"]),
            "deposit_cents": int(kit["deposit_cents"]),
            "issued_by": actor,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_issue(db, code)


def get_issue(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _ISSUE_SELECT, code, "agency issue")


def list_issues(
    db: Database,
    kit_code: str | None = None,
    agency: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, AGENCY_ISSUE_STATUSES)
    return list_select(
        db,
        _ISSUE_SELECT,
        "x.ends_on, x.code",
        limit,
        ("k.code", kit_code or None),
        ("x.agency_code", agency or None),
        ("x.status", cleaned),
    )


@mutation
def return_kit(db: Database, actor: str, code: str, returned_garments: int, on: str) -> Row:
    returned = require_count(returned_garments, "returned garments")
    day = v.parse_date(on, "returned on").isoformat()
    issue = get_issue(db, code)
    if issue["status"] != "issued":
        raise StateError(f"agency issue {code} is {issue['status']}; the kit is not out")
    if day < str(issue["starts_on"]):
        raise ValidationError(f"agency issue {code} cannot come back before it starts")
    kit = kit_row(db, str(issue["kit_code"]))
    total = int(kit["garments_per_kit"])
    if returned > total:
        raise ValidationError(
            f"return of {returned} garments exceeds the {total} in kit {issue['kit_code']}"
        )
    missing = total - returned
    missing_charge = round_div(int(kit["replacement_total_cents"]) * missing, total)
    owing = int(issue["charge_cents"]) + missing_charge
    applied = min(int(issue["deposit_cents"]), owing)
    db.execute(
        "UPDATE depot_agency_issues SET returned_on = ?, returned_garments = ?,"
        " missing_garments = ?, missing_charge_cents = ?, deposit_applied_cents = ?,"
        " refund_cents = ?, balance_cents = ?, net_balance_cents = ?,"
        " status = 'returned' WHERE id = ?",
        (
            day,
            returned,
            missing,
            missing_charge,
            applied,
            int(issue["deposit_cents"]) - applied,
            owing - applied,
            owing - applied,
            issue["id"],
        ),
    )
    audit_row(
        db,
        actor,
        "depot_agency_issue.return",
        "depot_agency_issue",
        int(issue["id"]),
        {"code": code, "returned_garments": returned, "missing_garments": missing, "on": day},
    )
    return get_issue(db, code)


@mutation
def close_issue(db: Database, actor: str, code: str, on: str, waive_cents: int = 0) -> Row:
    waive = require_cents(waive_cents, "waived cents")
    day = v.parse_date(on, "closed on").isoformat()
    issue = get_issue(db, code)
    if issue["status"] != "returned":
        raise StateError(f"agency issue {code} is {issue['status']}; closing needs a return")
    require_second_person(actor, str(issue["issued_by"]), f"closing agency issue {code}")
    if waive > int(issue["balance_cents"]):
        raise ValidationError(
            f"waiver of {waive} cents exceeds the {issue['balance_cents']}-cent"
            f" balance on agency issue {code}"
        )
    if int(issue["balance_cents"]) - waive > 0:
        raise ConflictError(
            f"agency issue {code} still owes"
            f" {int(issue['balance_cents']) - waive} cents; settle or waive it to close"
        )
    db.execute(
        "UPDATE depot_agency_issues SET waived_cents = ?, net_balance_cents = 0,"
        " status = 'closed', closed_by = ?, closed_on = ? WHERE id = ?",
        (waive, actor, day, issue["id"]),
    )
    audit_row(
        db,
        actor,
        "depot_agency_issue.close",
        "depot_agency_issue",
        int(issue["id"]),
        {"code": code, "waived_cents": waive, "on": day},
    )
    return get_issue(db, code)
