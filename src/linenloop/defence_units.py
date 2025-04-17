"""Defence units and their laundry/uniform/decon contracts.

A unit -- battalion, fire station, police division -- sits under the
customer who pays, so billing never has to guess. A contract prices
pieces for one unit: wash price and replacement value per item, a
turnaround promise in hours, an urgency surcharge in basis points
(applied per late day on deployment returns), and a minimum charge
the period statement enforces. Kits, uniform programmes and
deployments snapshot these prices, so re-pricing a contract line
never rewrites history already issued.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.defence_common import (
    UNIT_KINDS,
    create_row,
    customer_row,
    fetch_coded,
    list_rows,
    require_pieces,
    stamp,
)
from linenloop.errors import StateError
from linenloop.records import check_transition, record_status_change

_UNIT_SELECT = (
    "SELECT x.*, cu.code AS customer_code FROM defence_units x"
    " JOIN customers cu ON cu.id = x.customer_id"
)
UNIT_STATUSES = ("active", "suspended", "disbanded")
_UNIT_TRANSITIONS = {
    "active": ("suspended", "disbanded"),
    "suspended": ("active", "disbanded"),
    "disbanded": (),
}


@mutation
def add_unit(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    name: str,
    kind: str,
    personnel: int = 0,
    location: str = "",
) -> Row:
    """Register a unit under its billing customer."""
    code = v.require_code(code, "unit code")
    customer = customer_row(db, customer_code)
    create_row(
        db,
        actor,
        "defence_units",
        "defence_unit",
        "unit",
        {
            "code": code,
            "customer_id": customer["id"],
            "name": v.require_text(name, "name"),
            "kind": v.require_choice(kind, UNIT_KINDS, "unit kind"),
            "personnel": require_pieces(personnel, "personnel"),
            "location": v.optional_text(location, "location"),
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "customer": customer_code},
    )
    return get_unit(db, code)


def get_unit(db: Database, code: str) -> Row:
    return fetch_coded(db, _UNIT_SELECT, code, "unit")


def list_units(
    db: Database, kind: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned_status = v.check_listing(limit, status, UNIT_STATUSES)
    cleaned_kind = v.require_choice(kind, UNIT_KINDS, "kind") if kind else None
    return list_rows(
        db, _UNIT_SELECT, "x.code", limit, ("x.kind", cleaned_kind), ("x.status", cleaned_status)
    )


def require_active_unit(db: Database, code: str) -> Row:
    unit = get_unit(db, code)
    if unit["status"] != "active":
        raise StateError(f"unit {code} is {unit['status']}; this needs an active unit")
    return unit


@mutation
def set_unit_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Suspend, reactivate or disband a unit; disbanded is terminal.

    A unit cannot disband under live commitments -- an active
    contract, a deployment still out, or uniform sets still issued
    would be orphaned with nobody to return them.
    """
    status = v.require_choice(status, UNIT_STATUSES, "status")
    unit = get_unit(db, code)
    check_transition(str(unit["status"]), status, _UNIT_TRANSITIONS, "unit", code)
    if status == "disbanded":
        blockers = db.query_one(
            "SELECT (SELECT COUNT(*) FROM defence_contracts"
            " WHERE unit_id = ? AND status = 'active')"
            " + (SELECT COUNT(*) FROM defence_deployments"
            " WHERE unit_id = ? AND status IN ('issued','deployed','returning'))"
            " + (SELECT COUNT(*) FROM defence_issues"
            " WHERE unit_id = ? AND status = 'issued') AS n",
            (unit["id"], unit["id"], unit["id"]),
        )
        if blockers and int(blockers["n"]):
            raise StateError(
                f"unit {code} has {blockers['n']} live commitment(s); close them before disbanding"
            )
    record_status_change(db, actor, "defence_units", "defence_unit", code, unit, status)
    return get_unit(db, code)
