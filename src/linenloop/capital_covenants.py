"""Covenant tests and breach waivers.

A test records the two money inputs behind a ratio -- debt and
EBITDA, EBITDA and interest, current assets and current
liabilities -- and derives the ratio in basis points with one
rounding, so the stored ratio can always be recomputed from the
stored inputs. Headroom is signed in the direction of safety:
positive passes, negative breaches, by exactly that many basis
points. The threshold and comparator are snapshotted onto the
test, so redefining a covenant never rewrites history. A breach
may be waived, but only by a second person against whoever
requested the waiver; the test keeps its ``fail`` result and gains
a ``waived`` status, because a waived breach is still a breach
that happened.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.capital_common import (
    require_cents,
    require_second_person,
    round_div,
    stamp,
)
from linenloop.capital_facilities import get_covenant
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import create_coded, fetch_coded_row, list_select, move_status

TEST_RESULTS = ("pass", "fail")
WAIVER_STATUSES = ("requested", "approved", "rejected")
_WAIVER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "requested": ("approved", "rejected"),
    "approved": (),
    "rejected": (),
}

_TEST_SELECT = (
    "SELECT x.*, c.code AS covenant_code, f.code AS facility_code"
    " FROM capital_covenant_tests x"
    " JOIN capital_covenants c ON c.id = x.covenant_id"
    " JOIN capital_facilities f ON f.id = c.facility_id"
)
_WAIVER_SELECT = (
    "SELECT x.*, t.code AS test_code, c.code AS covenant_code"
    " FROM capital_waivers x"
    " JOIN capital_covenant_tests t ON t.id = x.test_id"
    " JOIN capital_covenants c ON c.id = t.covenant_id"
)


@mutation
def record_test(
    db: Database,
    actor: str,
    code: str,
    covenant_code: str,
    period_end: str,
    numerator_cents: int,
    denominator_cents: int,
    tested_on: str,
) -> Row:
    code = v.require_code(code, "covenant test code")
    period = v.parse_date(period_end, "period end").isoformat()
    tested = v.parse_date(tested_on, "tested on").isoformat()
    numerator = require_cents(numerator_cents, "numerator cents")
    denominator = require_cents(denominator_cents, "denominator cents", 1)
    covenant = get_covenant(db, covenant_code)
    if covenant["status"] != "active":
        raise StateError(f"covenant {covenant_code} is {covenant['status']}; tests need active")
    existing = db.query_one(
        "SELECT code FROM capital_covenant_tests WHERE covenant_id = ? AND period_end = ?",
        (covenant["id"], period),
    )
    if existing:
        raise ConflictError(
            f"covenant {covenant_code} already has test {existing['code']} for {period}"
        )
    ratio = round_div(numerator * 10000, denominator)
    threshold = int(covenant["threshold_bps"])
    comparator = str(covenant["comparator"])
    headroom = threshold - ratio if comparator == "max" else ratio - threshold
    create_coded(
        db,
        actor,
        "capital_covenant_tests",
        "capital_covenant_test",
        "covenant test",
        {
            "code": code,
            "covenant_id": int(covenant["id"]),
            "period_end": period,
            "numerator_cents": numerator,
            "denominator_cents": denominator,
            "ratio_bps": ratio,
            "threshold_bps": threshold,
            "comparator": comparator,
            "result": "pass" if headroom >= 0 else "fail",
            "headroom_bps": headroom,
            "tested_by": actor,
            "tested_on": tested,
            "created_by": actor,
            "created_at": stamp(),
        },
        {
            "code": code,
            "covenant_code": covenant_code,
            "ratio_bps": ratio,
            "headroom_bps": headroom,
        },
    )
    return get_test(db, code)


def get_test(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _TEST_SELECT, code, "covenant test")


def list_tests(
    db: Database,
    covenant_code: str | None = None,
    result: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, result, TEST_RESULTS)
    return list_select(
        db,
        _TEST_SELECT,
        "x.period_end, x.code",
        limit,
        ("c.code", covenant_code or None),
        ("x.result", cleaned),
    )


@mutation
def request_waiver(
    db: Database,
    actor: str,
    code: str,
    test_code: str,
    reason: str,
    requested_on: str,
    expires_on: str,
) -> Row:
    code = v.require_code(code, "waiver code")
    requested = v.parse_date(requested_on, "requested on")
    expires = v.parse_date(expires_on, "expires on")
    if expires < requested:
        raise ValidationError("waiver expires before it is requested")
    test = get_test(db, test_code)
    if test["result"] != "fail" or test["status"] != "recorded":
        raise StateError(
            f"covenant test {test_code} is {test['result']}/{test['status']};"
            " only a recorded breach can be waived"
        )
    live = db.query_one(
        "SELECT code FROM capital_waivers WHERE test_id = ?"
        " AND status IN ('requested', 'approved')",
        (test["id"],),
    )
    if live:
        raise ConflictError(f"covenant test {test_code} already has waiver {live['code']}")
    create_coded(
        db,
        actor,
        "capital_waivers",
        "capital_waiver",
        "covenant waiver",
        {
            "code": code,
            "test_id": int(test["id"]),
            "reason": v.require_text(reason, "waiver reason", 500),
            "requested_by": actor,
            "requested_on": requested.isoformat(),
            "expires_on": expires.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_waiver(db, code)


def get_waiver(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _WAIVER_SELECT, code, "covenant waiver")


def list_waivers(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, WAIVER_STATUSES)
    return list_select(db, _WAIVER_SELECT, "x.requested_on, x.code", limit, ("x.status", cleaned))


@mutation
def decide_waiver(db: Database, actor: str, code: str, decision: str, on: str) -> Row:
    """Approve or reject a waiver; never the requester."""
    target = v.require_choice(decision, ("approved", "rejected"), "decision")
    day = v.parse_date(on, "decided on").isoformat()
    waiver = get_waiver(db, code)
    require_second_person(actor, str(waiver["requested_by"]), f"waiver {code} decision")
    move_status(
        db,
        actor,
        "capital_waivers",
        "capital_waiver",
        "covenant waiver",
        waiver,
        target,
        _WAIVER_TRANSITIONS,
        extra={"decided_by": actor, "decided_on": day},
    )
    if target == "approved":
        db.execute(
            "UPDATE capital_covenant_tests SET status = 'waived' WHERE id = ?",
            (waiver["test_id"],),
        )
    return get_waiver(db, code)
