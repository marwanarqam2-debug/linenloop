"""Student term contracts: rooms let by the whole week.

A term contract is the student-hall counterpart of a booking:
one resident, one room, a span of whole weeks charged weekly
with a deposit held against damage and loss. Whole weeks are
enforced because a term that ends mid-week would leave the
weekly charge, the move-out changeover and the next resident's
move-in all arguing about the same nights. Overlap is refused
against live contracts of the room, move-in and move-out are
dated inside the term, and the total is the weekly charge times
the weeks -- computed once at signing, never re-derived from a
price that may have moved since.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.records import create_coded, fetch_coded_row, list_select, move_status, stamp
from linenloop.stay_common import require_cents, require_no_overlap, round_div
from linenloop.stay_properties import get_unit, require_active_unit

TERM_STATUSES = ("draft", "active", "completed", "terminated", "cancelled")
_TERM_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "cancelled"),
    "active": ("completed", "terminated"),
    "completed": (),
    "terminated": (),
    "cancelled": (),
}
_TERM_SELECT = (
    "SELECT x.*, u.code AS unit_code, u.unit_kind AS unit_kind,"
    " p.code AS property_code, p.kind AS property_kind FROM stay_term_contracts x"
    " JOIN stay_units u ON u.id = x.unit_id"
    " JOIN stay_properties p ON p.id = u.property_id"
)


@mutation
def add_term_contract(
    db: Database,
    actor: str,
    code: str,
    unit_code: str,
    resident_ref: str,
    starts_on: str,
    ends_on: str,
    weekly_charge_cents: int,
    deposit_cents: int = 0,
    guarantor_ref: str = "",
) -> Row:
    """Draft a whole-week term contract for a student room."""
    unit = require_active_unit(db, unit_code)
    if unit["property_kind"] != "student_hall":
        raise StateError(
            f"unit {unit_code} is in a {unit['property_kind']} property;"
            " term contracts belong in student halls"
        )
    starts = v.parse_date(starts_on, "term starts on")
    ends = v.parse_date(ends_on, "term ends on")
    days = (ends - starts).days + 1
    if days < 7 or days % 7 != 0:
        raise ValidationError(
            f"a term contract spans whole weeks: {days} day(s) is not a multiple of 7"
        )
    weeks = days // 7
    if weeks > 104:
        raise ValidationError(f"a term contract spans at most 104 weeks: {weeks}")
    weekly = require_cents(weekly_charge_cents, "weekly charge cents", 1)
    deposit = require_cents(deposit_cents, "deposit cents", 0)
    total = weekly * weeks
    if deposit > total:
        raise ValidationError(
            f"deposit {deposit} cents exceeds the whole term charge {total} cents"
        )
    require_no_overlap(
        db,
        "SELECT code FROM stay_term_contracts WHERE unit_id = ?"
        " AND status IN ('draft', 'active') AND starts_on <= ? AND ? <= ends_on"
        " ORDER BY code LIMIT 1",
        (unit["id"], ends.isoformat(), starts.isoformat()),
        f"unit {unit_code} already has a term contract over that span",
    )
    code = v.require_code(code, "term contract code")
    create_coded(
        db,
        actor,
        "stay_term_contracts",
        "stay_term_contract",
        "term contract",
        {
            "code": code,
            "unit_id": int(unit["id"]),
            "resident_ref": v.require_code(resident_ref, "resident reference"),
            "guarantor_ref": (
                v.require_code(guarantor_ref, "guarantor reference")
                if guarantor_ref.strip()
                else ""
            ),
            "starts_on": starts.isoformat(),
            "ends_on": ends.isoformat(),
            "weeks": weeks,
            "weekly_charge_cents": weekly,
            "total_charge_cents": total,
            "deposit_cents": deposit,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_term_contract(db, code)


def get_term_contract(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _TERM_SELECT, code, "term contract")


def term_detail(db: Database, code: str) -> Row:
    """One term contract with its exact weekly arithmetic shown."""
    term = get_term_contract(db, code)
    return {
        **term,
        "days": int(term["weeks"]) * 7,
        "deposit_bps_of_total": (
            int(term["deposit_cents"]) * 10000 // int(term["total_charge_cents"])
            if int(term["total_charge_cents"])
            else 0
        ),
    }


def list_term_contracts(
    db: Database,
    unit_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, TERM_STATUSES)
    return list_select(
        db,
        _TERM_SELECT,
        "x.starts_on, x.code",
        limit,
        ("u.code", unit_code or None),
        ("x.status", cleaned),
    )


@mutation
def set_term_status(db: Database, actor: str, code: str, status: str, on: str = "") -> Row:
    """Move a resident in or out, dated inside the term."""
    term = get_term_contract(db, code)
    target = status.strip().lower()
    extra: dict[str, object] = {}
    if target in ("active", "completed", "terminated"):
        if not on:
            raise ValidationError(f"moving a term contract to {target} needs an --on date")
        day = v.parse_date(on, "moved on")
        if not str(term["starts_on"]) <= day.isoformat() <= str(term["ends_on"]):
            raise ValidationError(
                f"{day.isoformat()} is outside the term {term['starts_on']} to {term['ends_on']}"
            )
        if target == "active":
            unit = get_unit(db, str(term["unit_code"]))
            if unit["status"] != "active":
                raise StateError(
                    f"unit {term['unit_code']} is {unit['status']}; a resident cannot move into it"
                )
            extra = {"move_in_on": day.isoformat()}
        else:
            extra = {"move_out_on": day.isoformat()}
    move_status(
        db,
        actor,
        "stay_term_contracts",
        "stay_term_contract",
        "term contract",
        term,
        status,
        _TERM_TRANSITIONS,
        extra=extra,
    )
    return term_detail(db, code)


def term_charge_for_period(term: Row, period_start: date, period_end: date) -> int:
    """The exact cents a term owes for the overlap with a period.

    The weekly charge is prorated by overlapping days over seven
    as an exact fraction, rounded half away from zero once, so a
    charge run line can be checked by hand from the contract.
    """
    starts = max(date.fromisoformat(str(term["starts_on"])), period_start)
    ends = min(date.fromisoformat(str(term["ends_on"])), period_end)
    if ends < starts:
        return 0
    overlap_days = (ends - starts).days + 1
    return round_div(int(term["weekly_charge_cents"]) * overlap_days, 7)
