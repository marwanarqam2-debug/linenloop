"""Care-at-home visits linked to the exchanges that service them.

A visit is a scheduled call on a client home under a home-packs
programme, worked by a synthetic carer code. One home gets one
live visit per day -- a second booking is a conflict to resolve,
not a duplicate to ledger. Completing a visit requires the
visit-exchange that swapped the home's linen, and the link is
checked exactly: same programme, same home, same day, exchange
kind ``visit_exchange``. A missed visit may be rescheduled back
to scheduled; a completed or cancelled one is history.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.clinic_common import stamp, synthetic_code
from linenloop.clinic_exchanges import get_exchange
from linenloop.clinic_programmes import require_active_programme
from linenloop.clinic_sites import get_unit
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.records import create_coded, fetch_coded_row, list_select, move_status

VISIT_STATUSES = ("scheduled", "completed", "missed", "cancelled")
_VISIT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "scheduled": ("completed", "missed", "cancelled"),
    "missed": ("scheduled", "cancelled"),
    "completed": (),
    "cancelled": (),
}
_VISIT_SELECT = (
    "SELECT x.*, p.code AS programme_code, u.code AS unit_code,"
    " e.code AS exchange_code"
    " FROM clinic_visits x"
    " JOIN clinic_programmes p ON p.id = x.programme_id"
    " JOIN clinic_units u ON u.id = x.unit_id"
    " LEFT JOIN clinic_exchanges e ON e.id = x.exchange_id"
)


@mutation
def add_visit(
    db: Database,
    actor: str,
    code: str,
    programme_code: str,
    unit_code: str,
    visit_on: str,
    carer_code: str,
) -> Row:
    code = v.require_code(code, "visit code")
    programme = require_active_programme(db, programme_code)
    if programme["programme_kind"] != "home_packs":
        raise ConflictError(
            f"programme {programme_code} is {programme['programme_kind']};"
            " visits need a home_packs programme"
        )
    unit = get_unit(db, unit_code)
    if unit["site_id"] != programme["site_id"] or unit["unit_kind"] != "client_home":
        raise ConflictError(
            f"unit {unit_code} is a {unit['unit_kind']} at {unit['site_code']};"
            " a visit needs a client home of the programme's site"
        )
    day = v.parse_date(visit_on, "visit date")
    clash = db.query_one(
        "SELECT code FROM clinic_visits"
        " WHERE unit_id = ? AND visit_on = ? AND status IN ('scheduled', 'completed')",
        (unit["id"], day.isoformat()),
    )
    if clash:
        raise ConflictError(
            f"client home {unit_code} already has visit {clash['code']} on {day.isoformat()}"
        )
    create_coded(
        db,
        actor,
        "clinic_visits",
        "clinic_visit",
        "care visit",
        {
            "code": code,
            "programme_id": programme["id"],
            "unit_id": unit["id"],
            "visit_on": day.isoformat(),
            "carer_code": synthetic_code(carer_code, "carer code"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_visit(db, code)


def get_visit(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _VISIT_SELECT, code, "care visit")


def list_visits(
    db: Database,
    programme_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, VISIT_STATUSES)
    programme = v.require_code(programme_code, "programme code") if programme_code else None
    return list_select(
        db, _VISIT_SELECT, "x.visit_on, x.code", limit, ("p.code", programme), ("x.status", cleaned)
    )


@mutation
def move_visit(db: Database, actor: str, code: str, status: str, exchange_code: str = "") -> Row:
    visit = get_visit(db, code)
    target = v.require_choice(status, VISIT_STATUSES, "visit status")
    extra: dict[str, object] = {}
    if target == "completed":
        if not exchange_code.strip():
            raise ConflictError("completing a visit needs its visit-exchange code")
        exchange = get_exchange(db, exchange_code)
        if (
            exchange["programme_id"] != visit["programme_id"]
            or exchange["unit_id"] != visit["unit_id"]
            or exchange["exchange_kind"] != "visit_exchange"
            or str(exchange["occurred_at"])[:10] != str(visit["visit_on"])
        ):
            raise ConflictError(
                f"exchange {exchange_code} does not service visit {code}:"
                " programme, home, kind and day must all match"
            )
        extra = {"exchange_id": exchange["id"]}
    elif exchange_code.strip():
        raise ConflictError("only a completed visit links an exchange")
    if target == "scheduled" and visit["status"] == "missed":
        clash = db.query_one(
            "SELECT code FROM clinic_visits"
            " WHERE unit_id = ? AND visit_on = ? AND id <> ?"
            " AND status IN ('scheduled', 'completed')",
            (visit["unit_id"], visit["visit_on"], visit["id"]),
        )
        if clash:
            raise StateError(
                f"client home already has visit {clash['code']} on {visit['visit_on']}"
            )
    move_status(
        db,
        actor,
        "clinic_visits",
        "clinic_visit",
        "care visit",
        visit,
        target,
        _VISIT_TRANSITIONS,
        extra=extra,
    )
    return get_visit(db, code)
