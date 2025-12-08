"""Soil and contamination grading charges.

Field and factory garments come back graded -- light soil through
to chemical contamination -- and each grade is priced per piece.
A charge is drafted with a surcharge rate, built from one line per
grade, then assessed: base is the line sum, the surcharge is its
basis-point share rounded once, and the surcharge is apportioned
back across grade lines pro-rata to base with largest remainder,
so line totals sum to the charge total to the cent. Approval or
waiver is second-person against the assessor; a waived charge
keeps its assessed figures, because waiving a charge is a
decision about money that was genuinely owed.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.agri_common import (
    allocate_exact,
    bps_share,
    insert_child_row,
    require_bps,
    require_cents,
    require_count,
    require_second_person,
    stamp,
)
from linenloop.agri_holdings import get_site
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.records import (
    audit_row,
    check_transition,
    create_coded,
    fetch_coded_row,
    list_child_rows,
    list_select,
    move_status,
    require_active_row,
)

GRADES = ("light", "moderate", "heavy", "grease", "chemical", "biohazard")
CHARGE_STATUSES = ("draft", "assessed", "approved", "waived")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("assessed",),
    "assessed": ("approved", "waived"),
    "approved": (),
    "waived": (),
}

_SELECT = (
    "SELECT x.*, s.code AS site_code FROM agri_soil_charges x JOIN agri_sites s ON s.id = x.site_id"
)


@mutation
def add_charge(
    db: Database,
    actor: str,
    code: str,
    site_code: str,
    name: str,
    surcharge_bps: int = 0,
) -> Row:
    code = v.require_code(code, "soil charge code")
    site = get_site(db, site_code)
    require_active_row(site, "site", site_code)
    create_coded(
        db,
        actor,
        "agri_soil_charges",
        "agri_soil_charge",
        "soil charge",
        {
            "code": code,
            "site_id": int(site["id"]),
            "name": v.require_text(name, "soil charge name"),
            "surcharge_bps": require_bps(surcharge_bps, "surcharge bps"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_charge(db, code)


def _charge_row(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "soil charge")


def charge_lines(db: Database, charge_id: int, limit: int = 10000) -> list[Row]:
    return list_child_rows(db, "agri_soil_lines", "charge_id", charge_id, limit)


def get_charge(db: Database, code: str) -> Row:
    charge = _charge_row(db, code)
    charge["lines"] = charge_lines(db, int(charge["id"]))
    return charge


def list_charges(
    db: Database,
    site_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, CHARGE_STATUSES)
    return list_select(
        db,
        _SELECT,
        "x.code",
        limit,
        ("s.code", site_code or None),
        ("x.status", cleaned),
    )


@mutation
def add_line(
    db: Database,
    actor: str,
    charge_code: str,
    grade: str,
    pieces: int,
    rate_cents: int,
) -> Row:
    cleaned_grade = v.require_choice(grade, GRADES, "soil grade")
    count = require_count(pieces, "pieces", 1)
    rate = require_cents(rate_cents, "rate cents", 1)
    charge = _charge_row(db, charge_code)
    if charge["status"] != "draft":
        raise StateError(
            f"soil charge {charge_code} is {charge['status']}; grade lines need a draft charge"
        )
    duplicate = db.query_one(
        "SELECT id FROM agri_soil_lines WHERE charge_id = ? AND grade = ?",
        (charge["id"], cleaned_grade),
    )
    if duplicate:
        raise ConflictError(
            f"soil charge {charge_code} already has a {cleaned_grade} line;"
            " combine the pieces instead of splitting the grade"
        )
    insert_child_row(
        db,
        "agri_soil_lines",
        {
            "charge_id": int(charge["id"]),
            "grade": cleaned_grade,
            "pieces": count,
            "rate_cents": rate,
            "base_cents": count * rate,
        },
    )
    audit_row(
        db,
        actor,
        "agri_soil_charge.line_add",
        "agri_soil_charge",
        int(charge["id"]),
        {"code": charge_code, "grade": cleaned_grade, "pieces": count, "rate_cents": rate},
    )
    return get_charge(db, charge_code)


@mutation
def assess_charge(db: Database, actor: str, code: str, on: str) -> Row:
    """Fix base, surcharge and total; split the surcharge exactly."""
    day = v.parse_date(on, "assessed on").isoformat()
    charge = _charge_row(db, code)
    check_transition(str(charge["status"]), "assessed", _TRANSITIONS, "soil charge", code)
    lines = charge_lines(db, int(charge["id"]))
    if not lines:
        raise StateError(f"soil charge {code} has no grade lines; there is nothing to assess")
    base = sum(int(line["base_cents"]) for line in lines)
    surcharge = bps_share(base, int(charge["surcharge_bps"]))
    weights = [(str(line["grade"]), int(line["base_cents"])) for line in lines]
    shares = allocate_exact(surcharge, weights) if surcharge else {g: 0 for g, _ in weights}
    for line in lines:
        share = shares[str(line["grade"])]
        db.execute(
            "UPDATE agri_soil_lines SET surcharge_cents = ?, total_cents = ? WHERE id = ?",
            (share, int(line["base_cents"]) + share, line["id"]),
        )
    db.execute(
        "UPDATE agri_soil_charges SET base_cents = ?, surcharge_cents = ?,"
        " total_cents = ? WHERE id = ?",
        (base, surcharge, base + surcharge, charge["id"]),
    )
    move_status(
        db,
        actor,
        "agri_soil_charges",
        "agri_soil_charge",
        "soil charge",
        charge,
        "assessed",
        _TRANSITIONS,
        {"code": code, "base_cents": base, "surcharge_cents": surcharge},
        extra={"assessed_on": day, "assessed_by": actor},
    )
    return get_charge(db, code)


@mutation
def decide_charge(db: Database, actor: str, code: str, decision: str, on: str) -> Row:
    """Approve or waive an assessed charge; never the assessor."""
    target = v.require_choice(decision, ("approved", "waived"), "decision")
    day = v.parse_date(on, "decided on").isoformat()
    charge = _charge_row(db, code)
    check_transition(str(charge["status"]), target, _TRANSITIONS, "soil charge", code)
    require_second_person(actor, str(charge["assessed_by"]), f"soil charge {code} decision")
    move_status(
        db,
        actor,
        "agri_soil_charges",
        "agri_soil_charge",
        "soil charge",
        charge,
        target,
        _TRANSITIONS,
        extra={"decided_by": actor, "decided_on": day},
    )
    return get_charge(db, code)
