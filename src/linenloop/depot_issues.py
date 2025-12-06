"""Uniform issues: sets on one named wearer, accounted back.

An issue snapshots the programme's weekly set charge, capped at
the programme entitlement, one live issue per wearer per
programme so a second issue cannot quietly double a person's
holding. Returns and losses are recorded until every set is
accounted for; a lost set charges the replacement set price, and
closing with any of that charge waived is second-person against
whoever issued it.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.depot_common import (
    require_cents,
    require_count,
    require_second_person,
    stamp,
    worker_code,
)
from linenloop.depot_uniforms import programme_row
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    require_active_row,
)

ISSUE_STATUSES = ("issued", "part_returned", "returned", "closed")

_ISSUE_SELECT = (
    "SELECT x.*, p.code AS programme_code, p.role_kind AS role_kind,"
    " d.code AS depot_code FROM depot_uniform_issues x"
    " JOIN depot_uniform_programmes p ON p.id = x.programme_id"
    " JOIN depot_sites d ON d.id = p.depot_id"
)


@mutation
def add_issue(
    db: Database,
    actor: str,
    code: str,
    programme_code: str,
    worker: str,
    worker_name: str,
    size_code: str,
    sets_issued: int,
    issued_on: str,
    due_back_on: str,
) -> Row:
    worker = worker_code(worker)
    sets = require_count(sets_issued, "sets issued", 1, 14)
    issued = v.parse_date(issued_on, "issued on")
    due = v.parse_date(due_back_on, "due back on")
    if due < issued:
        raise ValidationError("uniform issue is due back before it is issued")
    programme = programme_row(db, programme_code)
    require_active_row(programme, "uniform programme", programme_code)
    if sets > int(programme["sets_per_person"]):
        raise ValidationError(
            f"issue of {sets} sets exceeds the {programme['sets_per_person']}-set"
            f" entitlement of programme {programme_code}"
        )
    live = db.query_one(
        "SELECT code FROM depot_uniform_issues WHERE programme_id = ? AND worker_code = ?"
        " AND status IN ('issued', 'part_returned')",
        (programme["id"], worker),
    )
    if live:
        raise ConflictError(
            f"worker {worker} already holds live uniform issue {live['code']}"
            f" under programme {programme_code}; account for it first"
        )
    create_coded(
        db,
        actor,
        "depot_uniform_issues",
        "depot_uniform_issue",
        "uniform issue",
        {
            "code": v.require_code(code, "uniform issue code"),
            "programme_id": int(programme["id"]),
            "worker_code": worker,
            "worker_name": v.require_text(worker_name, "worker name"),
            "size_code": v.require_code(size_code, "size code"),
            "sets_issued": sets,
            "issued_on": issued.isoformat(),
            "due_back_on": due.isoformat(),
            "charge_cents": sets * int(programme["weekly_set_charge_cents"]),
            "issued_by": actor,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_issue(db, code)


def get_issue(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _ISSUE_SELECT, code, "uniform issue")


def list_issues(
    db: Database,
    programme_code: str | None = None,
    worker: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, ISSUE_STATUSES)
    return list_select(
        db,
        _ISSUE_SELECT,
        "x.due_back_on, x.code",
        limit,
        ("p.code", programme_code or None),
        ("x.worker_code", worker or None),
        ("x.status", cleaned),
    )


@mutation
def record_return(
    db: Database,
    actor: str,
    code: str,
    returned_sets: int,
    lost_sets: int,
    on: str,
) -> Row:
    returned = require_count(returned_sets, "returned sets")
    lost = require_count(lost_sets, "lost sets")
    if returned + lost == 0:
        raise ValidationError("a uniform return records at least one set back or lost")
    day = v.parse_date(on, "returned on").isoformat()
    issue = get_issue(db, code)
    if issue["status"] not in ("issued", "part_returned"):
        raise StateError(f"uniform issue {code} is {issue['status']}; nothing is outstanding")
    if day < str(issue["issued_on"]):
        raise ValidationError(f"uniform issue {code} cannot come back before it was issued")
    total_returned = int(issue["returned_sets"]) + returned
    total_lost = int(issue["lost_sets"]) + lost
    if total_returned + total_lost > int(issue["sets_issued"]):
        raise ValidationError(
            f"return would account for {total_returned + total_lost} sets, more than"
            f" the {issue['sets_issued']} issued on {code}"
        )
    programme = programme_row(db, str(issue["programme_code"]))
    loss_charge = total_lost * int(programme["replacement_set_cents"])
    accounted = total_returned + total_lost == int(issue["sets_issued"])
    db.execute(
        "UPDATE depot_uniform_issues SET returned_sets = ?, lost_sets = ?,"
        " loss_charge_cents = ?, net_loss_cents = ?, status = ? WHERE id = ?",
        (
            total_returned,
            total_lost,
            loss_charge,
            loss_charge - int(issue["waived_cents"]),
            "returned" if accounted else "part_returned",
            issue["id"],
        ),
    )
    audit_row(
        db,
        actor,
        "depot_uniform_issue.return",
        "depot_uniform_issue",
        int(issue["id"]),
        {"code": code, "returned_sets": returned, "lost_sets": lost, "on": day},
    )
    return get_issue(db, code)


@mutation
def close_issue(db: Database, actor: str, code: str, on: str, waive_cents: int = 0) -> Row:
    waive = require_cents(waive_cents, "waived cents")
    day = v.parse_date(on, "closed on").isoformat()
    issue = get_issue(db, code)
    if issue["status"] != "returned":
        raise StateError(
            f"uniform issue {code} is {issue['status']}; closing needs every set accounted for"
        )
    if waive > int(issue["loss_charge_cents"]):
        raise ValidationError(
            f"waiver of {waive} cents exceeds the {issue['loss_charge_cents']}-cent"
            f" loss charge on issue {code}"
        )
    if waive:
        require_second_person(actor, str(issue["issued_by"]), f"waiving loss on issue {code}")
    db.execute(
        "UPDATE depot_uniform_issues SET waived_cents = ?, net_loss_cents = ?,"
        " status = 'closed', closed_by = ?, closed_on = ? WHERE id = ?",
        (waive, int(issue["loss_charge_cents"]) - waive, actor, day, issue["id"]),
    )
    audit_row(
        db,
        actor,
        "depot_uniform_issue.close",
        "depot_uniform_issue",
        int(issue["id"]),
        {"code": code, "waived_cents": waive, "on": day},
    )
    return get_issue(db, code)
