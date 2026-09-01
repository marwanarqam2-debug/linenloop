"""Alteration orders: retail tailoring after the fitting.

A workwear sale or a costume hire often ends with a hem, a taper
or a waist taken in. An alteration order binds a wearer, an
optional catalogue garment, a kind of work, a tailor and an exact
charge, and walks ``requested`` -> ``in_progress`` -> ``ready`` ->
``collected`` with dated stamps at each end. Ready after the due
date is recorded, not hidden: the overdue report is how the shop
learns its tailoring promises are optimistic. Collection before
ready refuses, cancellation after ready refuses -- the work is
done and the charge is owed -- and a cancelled order keeps its
charge on the record so the day's tailoring revenue reconciles.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.attire_common import ALTERATION_KINDS, party_code, require_cents
from linenloop.attire_fittings import get_wearer
from linenloop.attire_garments import get_garment
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError
from linenloop.records import create_coded, fetch_coded_row, list_select, move_status, stamp

ALTERATION_STATUSES = ("requested", "in_progress", "ready", "collected", "cancelled")
_ALTERATION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "requested": ("in_progress", "cancelled"),
    "in_progress": ("ready", "cancelled"),
    "ready": ("collected",),
    "collected": (),
    "cancelled": (),
}
_SELECT = (
    "SELECT x.*, w.code AS wearer_code, g.code AS garment_code"
    " FROM attire_alterations x JOIN attire_wearers w ON w.id = x.wearer_id"
    " LEFT JOIN attire_garments g ON g.id = x.garment_id"
)


@mutation
def add_alteration(
    db: Database,
    actor: str,
    code: str,
    wearer_code: str,
    kind: str,
    charge_cents: int,
    tailor: str,
    requested_on: str,
    due_on: str,
    *,
    garment_code: str = "",
) -> Row:
    """Open a tailoring order with an exact charge and due date."""
    code = v.require_code(code, "alteration code")
    wearer = get_wearer(db, wearer_code)
    garment_id = int(get_garment(db, garment_code)["id"]) if garment_code else None
    requested = v.parse_date(requested_on, "requested on")
    due = v.parse_date(due_on, "due on")
    if due < requested:
        raise StateError("alteration due on must not be before requested on")
    create_coded(
        db,
        actor,
        "attire_alterations",
        "attire_alteration",
        "alteration",
        {
            "code": code,
            "wearer_id": wearer["id"],
            "garment_id": garment_id,
            "kind": v.require_choice(kind, ALTERATION_KINDS, "alteration kind"),
            "charge_cents": require_cents(charge_cents, "alteration charge", 1),
            "tailor": party_code(tailor, "tailor code"),
            "requested_on": requested.isoformat(),
            "due_on": due.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_alteration(db, code)


def get_alteration(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "alteration")


def list_alterations(
    db: Database,
    status: str | None = None,
    tailor: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, ALTERATION_STATUSES)
    tailor_code = party_code(tailor, "tailor code") if tailor else None
    return list_select(
        db, _SELECT, "x.due_on, x.code", limit, ("x.status", cleaned), ("x.tailor", tailor_code)
    )


def overdue_alterations(db: Database, as_of: str) -> list[Row]:
    """Open orders past due, with days overdue stated."""
    day = v.parse_date(as_of, "as of date")
    rows = db.query(
        f"{_SELECT} WHERE x.status IN ('requested', 'in_progress')"
        " AND x.due_on < ? ORDER BY x.due_on, x.code",
        (day.isoformat(),),
    )
    for row in rows:
        row["days_overdue"] = (day - date.fromisoformat(str(row["due_on"]))).days
    return rows


@mutation
def move_alteration(db: Database, actor: str, code: str, status: str, *, on: str = "") -> Row:
    """Work an order forward with dated ready/collection stamps."""
    alteration = get_alteration(db, code)
    target = v.require_choice(status, ALTERATION_STATUSES, "status")
    extra: dict[str, object] = {}
    if target in ("ready", "collected"):
        if not on:
            raise StateError(f"alteration {target} needs an explicit date")
        day = v.parse_date(on, f"{target} on")
        if day < date.fromisoformat(str(alteration["requested_on"])):
            raise StateError(f"alteration cannot be {target} before it was requested")
        if (
            target == "collected"
            and alteration["ready_on"]
            and day < date.fromisoformat(str(alteration["ready_on"]))
        ):
            raise StateError("alteration cannot be collected before it was ready")
        extra["ready_on" if target == "ready" else "collected_on"] = day.isoformat()
    move_status(
        db,
        actor,
        "attire_alterations",
        "attire_alteration",
        "alteration",
        alteration,
        target,
        _ALTERATION_TRANSITIONS,
        extra=extra,
    )
    result = get_alteration(db, code)
    if target == "ready":
        result["late"] = str(result["ready_on"]) > str(result["due_on"])
    return result


def tailor_workload(db: Database, as_of: str) -> list[Row]:
    """Open tailoring per tailor: orders, value, earliest due date.

    The shop promises due dates tailor by tailor, so the workload
    view groups exactly that way; collected and cancelled orders
    are history and stay out of the count.
    """
    day = v.parse_date(as_of, "as of date")
    rows = db.query(
        "SELECT tailor, COUNT(*) AS open_orders,"
        " COALESCE(SUM(charge_cents), 0) AS open_value_cents,"
        " MIN(due_on) AS earliest_due_on,"
        " COALESCE(SUM(CASE WHEN due_on < ? THEN 1 ELSE 0 END), 0)"
        "   AS overdue_orders"
        " FROM attire_alterations"
        " WHERE status IN ('requested', 'in_progress')"
        " GROUP BY tailor ORDER BY tailor",
        (day.isoformat(),),
    )
    for row in rows:
        row["open_orders"] = int(row["open_orders"])
        row["open_value_cents"] = int(row["open_value_cents"])
        row["overdue_orders"] = int(row["overdue_orders"])
    return rows
