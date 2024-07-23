"""Institutions, houses and segregation rules.

An institution hangs off an existing customer (the care home, school,
university or student-housing operator that signs the contract) and
adds what the generic customer record cannot say: whether resident
property needs safeguarding workflows, how long lost property is
retained, and which wash stream each segregation class must take.
Houses are the boarding house / ward / floor / block a person belongs
to, with a stated capacity occupancy is checked against.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.careedu_common import (
    SEGREGATIONS,
    fetch_coded,
    fetch_institution,
    insert_coded,
    require_active,
    require_flag,
    require_strict_int,
    set_coded_status,
)
from linenloop.customers import get_customer
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError
from linenloop.items import WASH_PROGRAMS
from linenloop.records import list_select

INSTITUTION_KINDS = ("care_home", "school", "university", "student_housing")
INSTITUTION_STATUSES = ("active", "suspended", "closed")
HOUSE_KINDS = ("boarding_house", "ward", "floor", "block", "wing")
HOUSE_STATUSES = ("active", "closed")
RULE_STATUSES = ("active", "retired")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "closed"),
    "suspended": ("active", "closed"),
    "closed": (),
}
_SELECT = (
    "SELECT i.*, cu.code AS customer_code FROM careedu_institutions i"
    " JOIN customers cu ON cu.id = i.customer_id"
)
_HOUSE_SELECT = (
    "SELECT h.*, i.code AS institution_code,"
    " (SELECT COUNT(*) FROM careedu_people p WHERE p.house_id = h.id"
    " AND p.status = 'active') AS occupants"
    " FROM careedu_houses h JOIN careedu_institutions i ON i.id = h.institution_id"
)
_RULE_SELECT = (
    "SELECT r.*, i.code AS institution_code FROM careedu_segregation_rules r"
    " JOIN careedu_institutions i ON i.id = r.institution_id"
)


@mutation
def add_institution(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    kind: str,
    name: str,
    safeguarding_required: int,
    retention_days: int,
) -> Row:
    """Register an institution. Safeguarding and retention are explicit:
    a retention period nobody stated is not a default, it is unknown,
    and disposing of resident property on an invented schedule is
    exactly the failure this vertical exists to prevent."""
    code = v.require_code(code)
    customer = get_customer(db, customer_code)
    if str(customer["status"]) != "active":
        raise ConflictError(f"customer {customer_code} is {customer['status']}, not active")
    insert_coded(
        db,
        actor,
        "careedu_institutions",
        "careedu_institution",
        code,
        {
            "customer_id": int(customer["id"]),
            "kind": v.require_choice(kind, INSTITUTION_KINDS, "institution kind"),
            "name": v.require_text(name, "name"),
            "safeguarding_required": require_flag(safeguarding_required, "safeguarding required"),
            "retention_days": require_strict_int(retention_days, "retention days", 1, 3650),
        },
    )
    return get_institution(db, code)


def get_institution(db: Database, code: str) -> Row:
    return fetch_coded(
        db, "careedu_institutions", code, "institution", _SELECT + " WHERE i.code = ?"
    )


def list_institutions(
    db: Database, status: str | None = None, kind: str | None = None, limit: int = 500
) -> list[Row]:
    checked_kind = v.require_choice(kind, INSTITUTION_KINDS, "kind") if kind else None
    checked = v.check_listing(limit, status, INSTITUTION_STATUSES)
    return list_select(
        db, _SELECT, "i.code", limit, ("i.status", checked), ("i.kind", checked_kind)
    )


@mutation
def set_institution_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Suspend or close; closing refuses while people or collections are open."""
    institution = fetch_institution(db, code)
    if v.require_choice(status, INSTITUTION_STATUSES, "status") == "closed":
        open_people = db.query_one(
            "SELECT COUNT(*) AS n FROM careedu_people WHERE institution_id = ?"
            " AND status = 'active'",
            (institution["id"],),
        )
        open_coll = db.query_one(
            "SELECT COUNT(*) AS n FROM careedu_collections WHERE institution_id = ?"
            " AND status NOT IN ('returned', 'cancelled')",
            (institution["id"],),
        )
        if open_people and int(open_people["n"]):
            raise ConflictError(f"institution {code} still has active people")
        if open_coll and int(open_coll["n"]):
            raise ConflictError(f"institution {code} still has open collections")
    set_coded_status(
        db,
        actor,
        "careedu_institutions",
        "careedu_institution",
        code,
        status,
        INSTITUTION_STATUSES,
        _TRANSITIONS,
    )
    return get_institution(db, code)


@mutation
def add_house(
    db: Database,
    actor: str,
    code: str,
    institution_code: str,
    kind: str,
    name: str,
    capacity_people: int,
) -> Row:
    code = v.require_code(code)
    institution = fetch_institution(db, institution_code)
    require_active(institution, "institution", institution_code)
    insert_coded(
        db,
        actor,
        "careedu_houses",
        "careedu_house",
        code,
        {
            "institution_id": int(institution["id"]),
            "kind": v.require_choice(kind, HOUSE_KINDS, "house kind"),
            "name": v.require_text(name, "name"),
            "capacity_people": require_strict_int(capacity_people, "capacity people", 1, 100000),
        },
    )
    return get_house(db, code)


def get_house(db: Database, code: str) -> Row:
    row = fetch_coded(db, "careedu_houses", code, "house", _HOUSE_SELECT + " WHERE h.code = ?")
    row["free_places"] = int(row["capacity_people"]) - int(row["occupants"])
    return row


def list_houses(db: Database, institution_code: str | None = None, limit: int = 500) -> list[Row]:
    institution_id = (
        int(fetch_institution(db, institution_code)["id"]) if institution_code else None
    )
    rows = list_select(db, _HOUSE_SELECT, "h.code", limit, ("h.institution_id", institution_id))
    for row in rows:
        row["free_places"] = int(row["capacity_people"]) - int(row["occupants"])
    return rows


@mutation
def add_segregation_rule(
    db: Database,
    actor: str,
    code: str,
    institution_code: str,
    segregation: str,
    wash_program: str,
    max_load_grams: int,
    double_bag_required: int,
) -> Row:
    """State how one segregation stream is washed at one institution.

    One active rule per (institution, stream): a second rule for the
    same stream would leave the wash floor choosing between them, so
    it conflicts instead of silently superseding.
    """
    code = v.require_code(code)
    institution = fetch_institution(db, institution_code)
    require_active(institution, "institution", institution_code)
    stream = v.require_choice(segregation, SEGREGATIONS, "segregation")
    existing = db.query_one(
        "SELECT code FROM careedu_segregation_rules WHERE institution_id = ?"
        " AND segregation = ? AND status = 'active'",
        (institution["id"], stream),
    )
    if existing:
        raise ConflictError(
            f"institution {institution_code} already has an active {stream} rule:"
            f" {existing['code']}"
        )
    if stream == "infectious" and require_flag(double_bag_required, "double bag") == 0:
        raise ConflictError("infectious segregation always requires double-bagging")
    insert_coded(
        db,
        actor,
        "careedu_segregation_rules",
        "careedu_segregation_rule",
        code,
        {
            "institution_id": int(institution["id"]),
            "segregation": stream,
            "wash_program": v.require_choice(wash_program, WASH_PROGRAMS, "wash program"),
            "max_load_grams": require_strict_int(max_load_grams, "max load grams", 1, 10000000),
            "double_bag_required": require_flag(double_bag_required, "double bag required"),
        },
    )
    return fetch_coded(
        db,
        "careedu_segregation_rules",
        code,
        "segregation rule",
        _RULE_SELECT + " WHERE r.code = ?",
    )


def list_segregation_rules(db: Database, institution_code: str, limit: int = 500) -> list[Row]:
    institution = fetch_institution(db, institution_code)
    return list_select(
        db, _RULE_SELECT, "r.segregation", limit, ("r.institution_id", int(institution["id"]))
    )


def rule_for(db: Database, institution_id: int, segregation: str) -> Row:
    """The active rule for a stream, or a conflict naming the gap."""
    row = db.query_one(
        "SELECT * FROM careedu_segregation_rules WHERE institution_id = ?"
        " AND segregation = ? AND status = 'active'",
        (institution_id, segregation),
    )
    if row is None:
        raise ConflictError(f"no active segregation rule for {segregation} at this institution")
    return row
