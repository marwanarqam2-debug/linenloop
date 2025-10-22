"""Borrowing facilities and the covenants written into them.

A facility is a lender's committed limit with a drawn balance
that moves only through audited draw/repay moves, never past the
limit and never below zero. A covenant is one ratio promise on a
facility -- leverage at most 3.50x, interest cover at least
3.00x -- stated as a threshold in basis points of the ratio
(35000 is 3.50x) with a ``min`` or ``max`` comparator, so every
metric shares one unit and one test shape. Periodic tests and
breach waivers live in :mod:`linenloop.capital_covenants`.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.capital_common import (
    ratio_bps,
    require_bps,
    require_cents,
    require_ratio_bps,
    stamp,
)
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.records import audit_row, create_coded, fetch_coded_row, list_select, move_status

FACILITY_KINDS = ("revolving", "term", "overdraft")
FACILITY_STATUSES = ("draft", "active", "cancelled")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "cancelled"),
    "active": ("cancelled",),
    "cancelled": (),
}
METRIC_KINDS = (
    "leverage",
    "interest_cover",
    "current_ratio",
    "debt_service_cover",
    "liquidity_ratio",
)
COMPARATORS = ("min", "max")
MOVE_KINDS = ("activate", "draw", "repay", "cancel")

_FACILITY_SELECT = "SELECT x.* FROM capital_facilities x"
_COVENANT_SELECT = (
    "SELECT x.*, f.code AS facility_code,"
    " (SELECT t.result FROM capital_covenant_tests t WHERE t.covenant_id = x.id"
    "  ORDER BY t.period_end DESC, t.id DESC LIMIT 1) AS latest_result,"
    " (SELECT t.headroom_bps FROM capital_covenant_tests t WHERE t.covenant_id = x.id"
    "  ORDER BY t.period_end DESC, t.id DESC LIMIT 1) AS latest_headroom_bps"
    " FROM capital_covenants x JOIN capital_facilities f ON f.id = x.facility_id"
)


def _decorate(facility: Row) -> Row:
    facility["utilisation_bps"] = ratio_bps(
        int(facility["drawn_cents"]), int(facility["limit_cents"])
    )
    facility["headroom_cents"] = int(facility["limit_cents"]) - int(facility["drawn_cents"])
    return facility


@mutation
def add_facility(
    db: Database,
    actor: str,
    code: str,
    name: str,
    lender: str,
    facility_kind: str,
    limit_cents: int,
    starts_on: str,
    matures_on: str,
    margin_bps: int = 0,
) -> Row:
    code = v.require_code(code, "facility code")
    kind = v.require_choice(facility_kind, FACILITY_KINDS, "facility kind")
    start, matures = v.parse_period(starts_on, matures_on)
    create_coded(
        db,
        actor,
        "capital_facilities",
        "capital_facility",
        "facility",
        {
            "code": code,
            "name": v.require_text(name, "facility name"),
            "lender": v.require_text(lender, "lender"),
            "facility_kind": kind,
            "limit_cents": require_cents(limit_cents, "facility limit cents", 1),
            "margin_bps": require_bps(margin_bps, "margin bps"),
            "starts_on": start.isoformat(),
            "matures_on": matures.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_facility(db, code)


def get_facility(db: Database, code: str) -> Row:
    return _decorate(fetch_coded_row(db, _FACILITY_SELECT, code, "facility"))


def list_facilities(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, FACILITY_STATUSES)
    rows = list_select(db, _FACILITY_SELECT, "x.code", limit, ("x.status", cleaned))
    return [_decorate(row) for row in rows]


@mutation
def move_facility(
    db: Database, actor: str, code: str, kind: str, amount_cents: int = 0, on: str = ""
) -> Row:
    """Activate, draw, repay or cancel -- one audited move shape."""
    move = v.require_choice(kind, MOVE_KINDS, "facility move")
    if on:
        v.parse_date(on, "move date")
    facility = get_facility(db, code)
    if move in ("activate", "cancel"):
        if move == "cancel" and int(facility["drawn_cents"]) > 0:
            raise StateError(
                f"facility {code} still has {facility['drawn_cents']} cents drawn;"
                " repay before cancelling"
            )
        target = "active" if move == "activate" else "cancelled"
        move_status(
            db,
            actor,
            "capital_facilities",
            "capital_facility",
            "facility",
            facility,
            target,
            _TRANSITIONS,
        )
        return get_facility(db, code)
    if facility["status"] != "active":
        raise StateError(
            f"facility {code} is {facility['status']}; {move} needs an active facility"
        )
    amount = require_cents(amount_cents, "move cents", 1)
    drawn = int(facility["drawn_cents"]) + (amount if move == "draw" else -amount)
    if drawn > int(facility["limit_cents"]):
        raise ValidationError(
            f"drawing {amount} cents breaches facility {code} limit"
            f" {facility['limit_cents']} cents (drawn {facility['drawn_cents']})"
        )
    if drawn < 0:
        raise ValidationError(
            f"repaying {amount} cents exceeds the {facility['drawn_cents']} cents"
            f" drawn on facility {code}"
        )
    db.execute(
        "UPDATE capital_facilities SET drawn_cents = ? WHERE id = ?", (drawn, facility["id"])
    )
    audit_row(
        db,
        actor,
        f"capital_facility.{move}",
        "capital_facility",
        int(facility["id"]),
        {"code": code, "amount_cents": amount, "drawn_cents": drawn, "on": on},
    )
    return get_facility(db, code)


@mutation
def add_covenant(
    db: Database,
    actor: str,
    code: str,
    facility_code: str,
    name: str,
    metric_kind: str,
    comparator: str,
    threshold_bps: int,
) -> Row:
    code = v.require_code(code, "covenant code")
    metric = v.require_choice(metric_kind, METRIC_KINDS, "metric kind")
    bound = v.require_choice(comparator, COMPARATORS, "comparator")
    threshold = require_ratio_bps(threshold_bps, "threshold bps")
    if threshold == 0:
        raise ValidationError("threshold bps must be at least 1: a zero covenant tests nothing")
    facility = get_facility(db, facility_code)
    if facility["status"] == "cancelled":
        raise StateError(f"facility {facility_code} is cancelled; covenants need a live facility")
    create_coded(
        db,
        actor,
        "capital_covenants",
        "capital_covenant",
        "covenant",
        {
            "code": code,
            "facility_id": int(facility["id"]),
            "name": v.require_text(name, "covenant name"),
            "metric_kind": metric,
            "comparator": bound,
            "threshold_bps": threshold,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_covenant(db, code)


def get_covenant(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _COVENANT_SELECT, code, "covenant")


def list_covenants(db: Database, facility_code: str | None = None, limit: int = 500) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    return list_select(db, _COVENANT_SELECT, "x.code", limit, ("f.code", facility_code or None))
