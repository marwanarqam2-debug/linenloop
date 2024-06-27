"""Chef wear: personalised sets, sizes and soil exchange.

Builds on the existing wearer/fitting-profile records rather than
re-declaring people: an assignment binds one wearer at one site to
one uniform item in one size, with a stated number of sets and an
exchange cycle. Personalised sets (embroidered name/role) cannot
return to the pool, so an exchange that comes back short names the
missing sets and prices them at the item's replacement cost instead
of quietly issuing fresh ones. Routine soil exchange here is
distinct from the existing size-exchange history; a size change
updates the assignment and is audited with its reason.
"""

from __future__ import annotations

from datetime import timedelta

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.foodbev_common import (
    active_item,
    active_site,
    active_wearer,
    fetch_programme,
    require_count,
)
from linenloop.records import (
    check_transition,
    ensure_new_code,
    fetch_by_code,
    list_by_status,
    list_child_rows,
    record_status_change,
)

CHEF_ROLES = ("head_chef", "sous_chef", "chef_de_partie", "commis", "pastry", "porter")
ASSIGNMENT_STATUSES = ("active", "paused", "ended")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("paused", "ended"),
    "paused": ("active", "ended"),
    "ended": (),
}
_SELECT = (
    "SELECT a.*, w.code AS wearer_code, w.name AS wearer_name,"
    " cu.code AS customer_code, s.code AS site_code, i.code AS item_code,"
    " i.replacement_cents, p.code AS programme_code FROM chef_assignments a"
    " JOIN wearers w ON w.id = a.wearer_id"
    " JOIN customers cu ON cu.id = a.customer_id"
    " JOIN customer_sites s ON s.id = a.site_id"
    " JOIN items i ON i.id = a.item_id"
    " LEFT JOIN fb_programmes p ON p.id = a.programme_id"
)


def _decorate(db: Database, row: Row, as_of: str | None = None) -> Row:
    last = db.query_one(
        "SELECT MAX(exchanged_on) AS last_on FROM chef_exchanges WHERE assignment_id = ?",
        (row["id"],),
    )
    anchor = (last["last_on"] if last else None) or row["starts_on"]
    due = v.parse_date(str(anchor), "exchange anchor") + timedelta(
        days=int(row["exchange_cycle_days"])
    )
    row["last_exchange_on"] = last["last_on"] if last else None
    row["next_exchange_due_on"] = due.isoformat()
    if as_of is not None:
        day = v.parse_date(as_of, "as-of date")
        row["days_overdue"] = max(0, (day - due).days) if row["status"] == "active" else 0
        row["exchange_overdue"] = row["days_overdue"] > 0
    return row


@mutation
def add_assignment(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    site_code: str,
    wearer_code: str,
    item_code: str,
    chef_role: str,
    size_label: str,
    sets: int,
    exchange_cycle_days: int,
    starts_on: str,
    personalisation: str = "",
    programme_code: str | None = None,
) -> Row:
    """Assign personalised (or pooled) chef sets to one wearer.

    One active assignment per wearer+item: two sizes on record for
    the same jacket means the exchange desk guesses, so a size
    change goes through :func:`change_size` instead.
    """
    code = v.require_code(code)
    site = active_site(db, customer_code, site_code)
    wearer = active_wearer(db, wearer_code, int(site["customer_id"]), int(site["id"]))
    item = active_item(db, item_code, ("uniform", "other"))
    set_count = require_count(sets, "sets", 1, 50)
    cycle = require_count(exchange_cycle_days, "exchange cycle days", 1, 90)
    start = v.parse_date(starts_on, "start date")
    programme_id: int | None = None
    if programme_code:
        programme = fetch_programme(db, programme_code)
        if int(programme["site_id"]) != int(site["id"]):
            raise StateError(f"programme {programme_code} serves site {programme['site_code']}")
        programme_id = int(programme["id"])
    duplicate = db.query_one(
        "SELECT code FROM chef_assignments WHERE wearer_id = ? AND item_id = ?"
        " AND status IN ('active', 'paused')",
        (wearer["id"], item["id"]),
    )
    if duplicate:
        raise ConflictError(
            f"wearer {wearer_code} already has assignment {duplicate['code']} for {item_code}"
        )
    ensure_new_code(db, "chef_assignments", code, "chef assignment")
    cursor = db.execute(
        "INSERT INTO chef_assignments (code, customer_id, site_id, wearer_id, item_id,"
        " programme_id, chef_role, size_label, sets, exchange_cycle_days, personalisation,"
        " starts_on, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            site["customer_id"],
            site["id"],
            wearer["id"],
            item["id"],
            programme_id,
            v.require_choice(chef_role, CHEF_ROLES, "chef role"),
            v.require_text(size_label, "size", 30),
            set_count,
            cycle,
            v.optional_text(personalisation, "personalisation", 100),
            start.isoformat(),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "chef_assignment.add",
        "chef_assignment",
        int(cursor.lastrowid or 0),
        {"code": code, "wearer": wearer_code, "personalised": bool(personalisation.strip())},
    )
    return get_assignment(db, code)


def get_assignment(db: Database, code: str, as_of: str | None = None) -> Row:
    row = fetch_by_code(db, _SELECT + " WHERE a.code = ?", code, "chef assignment")
    row = _decorate(db, row, as_of)
    row["exchanges"] = list_child_rows(db, "chef_exchanges", "assignment_id", int(row["id"]), 500)
    return row


def list_assignments(
    db: Database, status: str | None = None, site_code: str | None = None, limit: int = 500
) -> list[Row]:
    rows = list_by_status(db, _SELECT, "a", ASSIGNMENT_STATUSES, status, limit)
    if site_code is not None:
        rows = [row for row in rows if row["site_code"] == site_code]
    return [_decorate(db, row) for row in rows]


@mutation
def set_assignment_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, ASSIGNMENT_STATUSES, "status")
    row = fetch_by_code(db, _SELECT + " WHERE a.code = ?", code, "chef assignment")
    check_transition(str(row["status"]), status, _TRANSITIONS, "chef assignment", code)
    record_status_change(db, actor, "chef_assignments", "chef_assignment", code, row, status)
    return get_assignment(db, code)


@mutation
def change_size(db: Database, actor: str, code: str, size_label: str, reason: str) -> Row:
    size = v.require_text(size_label, "size", 30)
    row = fetch_by_code(db, _SELECT + " WHERE a.code = ?", code, "chef assignment")
    if row["status"] == "ended":
        raise StateError(f"chef assignment {code} has ended")
    if size == row["size_label"]:
        raise ConflictError(f"chef assignment {code} is already size {size}")
    db.execute("UPDATE chef_assignments SET size_label = ? WHERE id = ?", (size, row["id"]))
    db.audit(
        actor,
        "chef_assignment.size",
        "chef_assignment",
        int(row["id"]),
        {
            "code": code,
            "from": row["size_label"],
            "to": size,
            "reason": v.require_text(reason, "reason"),
        },
    )
    return get_assignment(db, code)


@mutation
def record_exchange(
    db: Database,
    actor: str,
    code: str,
    exchanged_on: str,
    sets_returned_soiled: int,
    sets_issued_clean: int,
) -> Row:
    """Exchange soiled sets for clean ones.

    Clean issued may not exceed the assignment's sets; a short
    return is recorded as missing sets priced at replacement cost
    (personalised or not, the pieces are gone), never netted away.
    """
    day = v.parse_date(exchanged_on, "exchange date")
    returned = require_count(sets_returned_soiled, "sets returned soiled", 0, 50)
    issued = require_count(sets_issued_clean, "sets issued clean", 0, 50)
    if returned == 0 and issued == 0:
        raise ValidationError("an exchange that moves nothing is not an exchange")
    row = fetch_by_code(db, _SELECT + " WHERE a.code = ?", code, "chef assignment")
    if row["status"] != "active":
        raise StateError(f"chef assignment {code} is {row['status']}, not active")
    if issued > int(row["sets"]):
        raise ConflictError(
            f"assignment {code} holds {row['sets']} sets; issuing {issued} clean"
            " would put unrecorded stock on the wearer"
        )
    if returned > int(row["sets"]):
        raise ConflictError(f"assignment {code} holds {row['sets']} sets; {returned} returned")
    if day < v.parse_date(str(row["starts_on"]), "start date"):
        raise ValidationError(f"exchange date {day} is before the assignment starts")
    missing = max(0, issued - returned)
    charge = missing * int(row["replacement_cents"])
    cursor = db.execute(
        "INSERT INTO chef_exchanges (assignment_id, exchanged_on, sets_returned_soiled,"
        " sets_issued_clean, missing_sets, missing_charge_cents, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (row["id"], day.isoformat(), returned, issued, missing, charge, actor, utc_now()),
    )
    db.audit(
        actor,
        "chef_assignment.exchange",
        "chef_assignment",
        int(row["id"]),
        {
            "code": code,
            "missing_sets": missing,
            "missing_charge_cents": charge,
            "exchange_id": int(cursor.lastrowid or 0),
        },
    )
    result = get_assignment(db, code)
    result["exchange"] = {
        "exchanged_on": day.isoformat(),
        "sets_returned_soiled": returned,
        "sets_issued_clean": issued,
        "missing_sets": missing,
        "missing_charge_cents": charge,
    }
    return result


def overdue_exchanges(db: Database, as_of: str, limit: int = 500) -> list[Row]:
    """Active assignments past their exchange cycle, worst first."""
    v.parse_date(as_of, "as-of date")
    rows = [_decorate(db, row, as_of) for row in list_assignments(db, "active", limit=10000)]
    overdue = [row for row in rows if row["exchange_overdue"]]
    overdue.sort(key=lambda r: (-int(r["days_overdue"]), str(r["code"])))
    v.require_int(limit, "limit", 1, 10000)
    return overdue[:limit]
