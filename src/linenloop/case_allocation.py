"""Case pack allocation: FEFO reservation against the pack list.

Allocation picks first-expiry-first-out sterile packs in date on
the case day; a mandatory shortfall refuses the whole allocation.
Releasing from a prepared case drops it back to scheduled."""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.healthcare_common import (
    checked_moment,
    date_of,
    insert_row,
    set_pack_status,
    update_row,
)
from linenloop.sterile_packs import get_pack
from linenloop.theatre_procedures import list_procedure_pack_lines
from linenloop.theatre_scheduling import get_case, list_case_allocations


def _coverage(db: Database, case: Row) -> list[Row]:
    """Mandatory requirement versus allocated count, per pack type."""
    lines = list_procedure_pack_lines(db, str(case["procedure_code"]))
    allocations = list_case_allocations(db, str(case["code"]))
    held: dict[str, int] = {}
    for allocation in allocations:
        if allocation["status"] in ("reserved", "issued", "opened", "wasted"):
            key = str(allocation["pack_type_code"])
            held[key] = held.get(key, 0) + 1
    return [{**line, "allocated": held.get(str(line["pack_type_code"]), 0)} for line in lines]


def require_coverage(db: Database, case: Row) -> None:
    missing = [
        f"{line['pack_type_code']} {line['allocated']}/{line['quantity']}"
        for line in _coverage(db, case)
        if line["mandatory"] and int(line["allocated"]) < int(line["quantity"])
    ]
    if missing:
        raise ConflictError(
            f"case {case['code']} is short of mandatory packs: {', '.join(missing)}"
        )


def _allocate_one(db: Database, actor: str, case: Row, pack: Row, at: str) -> None:
    insert_row(
        db,
        "case_pack_allocations",
        {
            "case_id": int(case["id"]),
            "pack_id": int(pack["id"]),
            "allocated_at": checked_moment(at, "allocated at"),
            "pack_value_cents": int(pack["price_cents"]),
        },
    )
    set_pack_status(
        db,
        actor,
        pack,
        "case_reserved",
        "reserved",
        at,
        extra={
            "holder_customer_id": int(case["customer_id"]),
            "holder_site_id": int(case["site_id"]),
        },
        reference=str(case["code"]),
    )


@mutation
def allocate_case_packs(
    db: Database,
    actor: str,
    case_code: str,
    at: str,
    include_optional: bool = False,
) -> Row:
    """Allocate FEFO sterile packs for the case's pack list."""
    if type(include_optional) is not bool:
        raise ValidationError(f"include optional must be true or false: {include_optional!r}")
    case = get_case(db, case_code)
    if case["status"] not in ("scheduled", "prepared"):
        raise StateError(f"case {case_code} is {case['status']}")
    case_day = date_of(str(case["scheduled_at"]), "scheduled at")
    planned: list[Row] = []
    shortfalls: list[str] = []
    for line in _coverage(db, case):
        if not line["mandatory"] and not include_optional:
            continue
        needed = int(line["quantity"]) - int(line["allocated"])
        if needed <= 0:
            continue
        candidates = db.query(
            "SELECT p.*, t.price_cents FROM sterile_packs p"
            " JOIN sterile_pack_types t ON t.id = p.pack_type_id"
            " WHERE t.code = ? AND p.status = 'sterile'"
            " AND p.expires_on IS NOT NULL AND p.expires_on >= ?"
            " ORDER BY p.expires_on, p.code LIMIT ?",
            (line["pack_type_code"], case_day.isoformat(), needed),
        )
        if len(candidates) < needed:
            shortfalls.append(
                f"{line['pack_type_code']} needs {needed}, {len(candidates)} sterile in date"
            )
        planned.extend(candidates)
    if shortfalls:
        raise ConflictError(f"case {case_code} cannot be packed: {'; '.join(shortfalls)}")
    if not planned:
        raise StateError(f"case {case_code} already holds its full pack list")
    for pack in planned:
        _allocate_one(db, actor, case, pack, at)
    db.audit(
        actor,
        "case.allocate",
        "theatre_case",
        int(case["id"]),
        {"code": case_code, "packs": len(planned)},
    )
    return get_case(db, case_code)


@mutation
def reserve_case_pack(db: Database, actor: str, case_code: str, pack_code: str, at: str) -> Row:
    """Reserve one named pack; its type must be on the pack list."""
    case = get_case(db, case_code)
    if case["status"] not in ("scheduled", "prepared"):
        raise StateError(f"case {case_code} is {case['status']}")
    pack = get_pack(db, pack_code)
    if pack["status"] != "sterile":
        raise StateError(f"pack {pack_code} is {pack['status']}, not sterile")
    case_day = date_of(str(case["scheduled_at"]), "scheduled at")
    if not pack["expires_on"] or v.parse_date(str(pack["expires_on"]), "expires on") < case_day:
        raise ConflictError(f"pack {pack_code} expires {pack['expires_on']}, before the case")
    line = next(
        (row for row in _coverage(db, case) if row["pack_type_code"] == pack["pack_type_code"]),
        None,
    )
    if line is None:
        raise ConflictError(
            f"pack type {pack['pack_type_code']} is not on procedure"
            f" {case['procedure_code']}'s pack list"
        )
    if int(line["allocated"]) >= int(line["quantity"]):
        raise ConflictError(
            f"case {case_code} already holds {line['quantity']} x {pack['pack_type_code']}"
        )
    _allocate_one(db, actor, case, pack, at)
    db.audit(
        actor,
        "case.reserve",
        "theatre_case",
        int(case["id"]),
        {"code": case_code, "pack": pack_code},
    )
    return get_case(db, case_code)


@mutation
def release_case_pack(
    db: Database,
    actor: str,
    case_code: str,
    pack_code: str,
    at: str,
    reason: str = "",
) -> Row:
    case = get_case(db, case_code)
    if case["status"] not in ("scheduled", "prepared"):
        raise StateError(f"case {case_code} is {case['status']}")
    pack = get_pack(db, pack_code)
    allocation = db.query_one(
        "SELECT * FROM case_pack_allocations WHERE case_id = ? AND pack_id = ?",
        (case["id"], pack["id"]),
    )
    if allocation is None or allocation["status"] not in ("reserved", "issued"):
        raise NotFoundError(f"pack {pack_code} is not allocated to case {case_code}")
    set_pack_status(
        db,
        actor,
        pack,
        "case_released",
        "sterile",
        at,
        extra={
            "holder_customer_id": None,
            "holder_site_id": None,
            "issued_at": None,
        },
        detail=reason,
        reference=case_code,
    )
    db.execute(
        "UPDATE case_pack_allocations SET status = 'released', closed_at = ?"
        " WHERE case_id = ? AND pack_id = ?",
        (checked_moment(at, "at"), case["id"], pack["id"]),
    )
    if case["status"] == "prepared":
        update_row(db, "theatre_cases", int(case["id"]), {"status": "scheduled"})
    db.audit(
        actor,
        "case.release",
        "theatre_case",
        int(case["id"]),
        {"code": case_code, "pack": pack_code},
    )
    return get_case(db, case_code)


@mutation
def prepare_case(db: Database, actor: str, code: str, at: str) -> Row:
    """Mark prepared once mandatory coverage is allocated."""
    case = get_case(db, code)
    if case["status"] != "scheduled":
        raise StateError(f"case {code} is {case['status']}, not scheduled")
    require_coverage(db, case)
    update_row(db, "theatre_cases", int(case["id"]), {"status": "prepared"})
    db.audit(
        actor,
        "case.prepare",
        "theatre_case",
        int(case["id"]),
        {"code": code, "at": checked_moment(at, "at")},
    )
    return get_case(db, code)
