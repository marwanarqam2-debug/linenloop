"""Garment issues to seasonal cohorts: allowance, returns, losses.

Garments are issued against an active cohort, never more of one
kind than headcount times the sets-per-worker allowance -- the
same overall cannot be issued twice. Returns and losses are
recorded cumulatively; the lost charge is the replacement share
(basis points) of the cumulative lost value, recomputed from the
total each time so instalments cannot drift a cent. Closing an
issue with a lost charge is second-person against whoever issued
it: the person who handed garments out does not write them off.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.agri_cohorts import GARMENT_KINDS, get_cohort
from linenloop.agri_common import (
    bps_share,
    require_bps,
    require_cents,
    require_count,
    require_second_person,
    stamp,
)
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    check_transition,
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    require_active_row,
    sum_query,
)

ISSUE_STATUSES = ("issued", "part_returned", "returned", "closed")
_ISSUE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "issued": ("part_returned", "returned", "closed"),
    "part_returned": ("returned", "closed"),
    "returned": ("closed",),
    "closed": (),
}

_ISSUE_SELECT = (
    "SELECT x.*, c.code AS cohort_code, s.code AS site_code"
    " FROM agri_garment_issues x JOIN agri_cohorts c ON c.id = x.cohort_id"
    " JOIN agri_sites s ON s.id = c.site_id"
)


@mutation
def add_issue(
    db: Database,
    actor: str,
    code: str,
    cohort_code: str,
    garment_kind: str,
    quantity: int,
    unit_price_cents: int,
    issued_on: str,
    replacement_bps: int = 10000,
) -> Row:
    code = v.require_code(code, "garment issue code")
    kind = v.require_choice(garment_kind, GARMENT_KINDS, "garment kind")
    qty = require_count(quantity, "quantity", 1)
    price = require_cents(unit_price_cents, "unit price cents", 1)
    day = v.parse_date(issued_on, "issued on")
    cohort = get_cohort(db, cohort_code)
    require_active_row(cohort, "cohort", cohort_code)
    if not str(cohort["starts_on"]) <= day.isoformat() <= str(cohort["ends_on"]):
        raise ValidationError(
            f"issue date {day} sits outside cohort {cohort_code} season"
            f" {cohort['starts_on']}..{cohort['ends_on']}"
        )
    allowance = int(cohort["headcount"]) * int(cohort["sets_per_worker"])
    already = sum_query(
        db,
        "SELECT COALESCE(SUM(quantity), 0) AS total FROM agri_garment_issues"
        " WHERE cohort_id = ? AND garment_kind = ? AND status <> 'closed'",
        (cohort["id"], kind),
    )
    if already + qty > allowance:
        raise ConflictError(
            f"issuing {qty} {kind} would total {already + qty}, over cohort"
            f" {cohort_code} allowance {allowance}"
            f" ({cohort['headcount']} workers x {cohort['sets_per_worker']} sets)"
        )
    create_coded(
        db,
        actor,
        "agri_garment_issues",
        "agri_garment_issue",
        "garment issue",
        {
            "code": code,
            "cohort_id": int(cohort["id"]),
            "garment_kind": kind,
            "quantity": qty,
            "unit_price_cents": price,
            "total_cents": qty * price,
            "replacement_bps": require_bps(replacement_bps, "replacement bps"),
            "issued_on": day.isoformat(),
            "issued_by": actor,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_issue(db, code)


def get_issue(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _ISSUE_SELECT, code, "garment issue")


def list_issues(
    db: Database,
    cohort_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, ISSUE_STATUSES)
    return list_select(
        db,
        _ISSUE_SELECT,
        "x.issued_on, x.code",
        limit,
        ("c.code", cohort_code or None),
        ("x.status", cleaned),
    )


@mutation
def record_return(
    db: Database,
    actor: str,
    code: str,
    returned_quantity: int,
    lost_quantity: int,
    on: str,
) -> Row:
    """Record returned/lost garments; the lost charge stays exact."""
    day = v.parse_date(on, "return date").isoformat()
    returned = require_count(returned_quantity, "returned quantity")
    lost = require_count(lost_quantity, "lost quantity")
    if returned == 0 and lost == 0:
        raise ValidationError("a return must record at least one returned or lost garment")
    issue = get_issue(db, code)
    if issue["status"] in ("returned", "closed"):
        raise StateError(f"garment issue {code} is {issue['status']}; nothing is outstanding")
    total_returned = int(issue["returned_quantity"]) + returned
    total_lost = int(issue["lost_quantity"]) + lost
    if total_returned + total_lost > int(issue["quantity"]):
        raise ValidationError(
            f"returned {total_returned} plus lost {total_lost} exceeds the"
            f" {issue['quantity']} garments issued on {code}"
        )
    charge = bps_share(total_lost * int(issue["unit_price_cents"]), int(issue["replacement_bps"]))
    status = (
        "returned" if total_returned + total_lost == int(issue["quantity"]) else "part_returned"
    )
    db.execute(
        "UPDATE agri_garment_issues SET returned_quantity = ?, lost_quantity = ?,"
        " lost_charge_cents = ?, status = ? WHERE id = ?",
        (total_returned, total_lost, charge, status, issue["id"]),
    )
    audit_row(
        db,
        actor,
        "agri_garment_issue.return",
        "agri_garment_issue",
        int(issue["id"]),
        {
            "code": code,
            "returned_quantity": total_returned,
            "lost_quantity": total_lost,
            "lost_charge_cents": charge,
            "on": day,
        },
    )
    return get_issue(db, code)


@mutation
def close_issue(db: Database, actor: str, code: str, on: str) -> Row:
    day = v.parse_date(on, "closed on").isoformat()
    issue = get_issue(db, code)
    check_transition(str(issue["status"]), "closed", _ISSUE_TRANSITIONS, "garment issue", code)
    outstanding = (
        int(issue["quantity"]) - int(issue["returned_quantity"]) - int(issue["lost_quantity"])
    )
    if outstanding:
        raise StateError(
            f"garment issue {code} still has {outstanding} garment(s) outstanding;"
            " record returns and losses before closing"
        )
    if int(issue["lost_charge_cents"]) > 0:
        require_second_person(actor, str(issue["issued_by"]), f"issue {code} write-off")
    move_status(
        db,
        actor,
        "agri_garment_issues",
        "agri_garment_issue",
        "garment issue",
        issue,
        "closed",
        _ISSUE_TRANSITIONS,
        extra={"closed_on": day, "closed_by": actor},
    )
    return get_issue(db, code)
