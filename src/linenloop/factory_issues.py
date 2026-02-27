"""Garment issue, return and loss, per coded worker.

Issue is where the programme meets the person: the garment must
be in stock, dressed for the worker's role at the worker's plant,
and the worker's size -- a coverall that does not fit is not PPE.
A worker may hold at most the programme's sets-per-worker at
once, so stock cannot quietly accumulate in one locker. Return
routes by condition: damaged goes to repair, everything else
through the laundry with its wash counted (retiring at rated
life). Loss charges the garment's replacement cost to the issue
record, exactly, and closes the garment as lost. Overdue is a
report against an explicit date; nothing reads the clock.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.factory_common import stamp
from linenloop.factory_garments import get_garment, record_wash
from linenloop.factory_people import get_worker
from linenloop.factory_programmes import get_programme
from linenloop.records import audit_row, create_coded, fetch_coded_row, list_select

ISSUE_STATUSES = ("issued", "returned", "lost")
CONDITIONS = ("good", "soiled", "damaged")

_SELECT = (
    "SELECT x.*, w.code AS worker_code, w.role_code AS role_code,"
    " g.code AS garment_code FROM factory_issues x"
    " JOIN factory_workers w ON w.id = x.worker_id"
    " JOIN factory_garments g ON g.id = x.garment_id"
)


@mutation
def add_issue(
    db: Database,
    actor: str,
    code: str,
    worker: str,
    garment_code: str,
    issued_on: str,
    due_back_on: str,
    condition_out: str = "good",
) -> Row:
    code = v.require_code(code, "issue code")
    issued = v.parse_date(issued_on, "issued on")
    due = v.parse_date(due_back_on, "due back on")
    if due < issued:
        raise ValidationError("an issue cannot be due back before it is issued")
    condition = v.require_choice(condition_out, CONDITIONS, "condition out")
    if condition == "damaged":
        raise ValidationError("a damaged garment is repaired, not issued")
    person = get_worker(db, worker)
    if person["status"] != "active":
        raise StateError(f"worker {worker} is {person['status']}; garments are not issued")
    garment = get_garment(db, garment_code)
    if garment["status"] != "in_stock":
        raise StateError(f"garment {garment_code} is {garment['status']}, not in stock")
    if int(garment["plant_id"]) != int(person["plant_id"]):
        raise ValidationError(f"garment {garment_code} belongs to a different plant")
    if garment["role_code"] != person["role_code"]:
        raise ValidationError(
            f"garment {garment_code} dresses role {garment['role_code']}, not {person['role_code']}"
        )
    if garment["size_code"] != person["size_code"]:
        raise ValidationError(
            f"garment {garment_code} is size {garment['size_code']};"
            f" worker {worker} wears {person['size_code']}"
        )
    programme = get_programme(db, str(garment["programme_code"]))
    held = db.query_one(
        "SELECT COUNT(*) AS n FROM factory_issues WHERE worker_id = ? AND status = 'issued'",
        (person["id"],),
    )
    if held is not None and int(held["n"]) >= int(programme["sets_per_worker"]):
        raise ConflictError(
            f"worker {worker} already holds {held['n']} garment(s);"
            f" programme {programme['code']} allows {programme['sets_per_worker']} set(s)"
        )
    create_coded(
        db,
        actor,
        "factory_issues",
        "factory_issue",
        "issue",
        {
            "code": code,
            "worker_id": int(person["id"]),
            "garment_id": int(garment["id"]),
            "issued_on": issued.isoformat(),
            "due_back_on": due.isoformat(),
            "condition_out": condition,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    db.execute("UPDATE factory_garments SET status = 'issued' WHERE id = ?", (garment["id"],))
    return get_issue(db, code)


def get_issue(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "issue")


def list_issues(
    db: Database, worker: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, ISSUE_STATUSES)
    return list_select(
        db,
        _SELECT,
        "x.due_back_on, x.code",
        limit,
        ("w.code", worker or None),
        ("x.status", cleaned),
    )


def _open_issue(db: Database, code: str) -> Row:
    issue = get_issue(db, code)
    if issue["status"] != "issued":
        raise StateError(f"issue {code} is {issue['status']}; it is not open")
    return issue


@mutation
def return_issue(
    db: Database, actor: str, code: str, returned_on: str, condition_in: str = "soiled"
) -> Row:
    issue = _open_issue(db, code)
    returned = v.parse_date(returned_on, "returned on")
    if returned < v.parse_date(str(issue["issued_on"]), "issued on"):
        raise ValidationError("a garment cannot be returned before it was issued")
    condition = v.require_choice(condition_in, CONDITIONS, "condition in")
    garment = get_garment(db, str(issue["garment_code"]))
    if condition == "damaged":
        garment_status = "repair"
        db.execute("UPDATE factory_garments SET status = 'repair' WHERE id = ?", (garment["id"],))
    else:
        garment_status = record_wash(db, garment)
    db.execute(
        "UPDATE factory_issues SET status = 'returned', returned_on = ?, condition_in = ?"
        " WHERE id = ?",
        (returned.isoformat(), condition, issue["id"]),
    )
    audit_row(
        db,
        actor,
        "factory_issue.return",
        "factory_issue",
        int(issue["id"]),
        {"code": code, "condition_in": condition, "garment_status": garment_status},
    )
    result = get_issue(db, code)
    result["garment_status"] = garment_status
    return result


@mutation
def lose_issue(db: Database, actor: str, code: str, on: str) -> Row:
    """Close an issue as lost; replacement cost is the exact charge."""
    issue = _open_issue(db, code)
    lost_on = v.parse_date(on, "lost on")
    if lost_on < v.parse_date(str(issue["issued_on"]), "issued on"):
        raise ValidationError("a garment cannot be lost before it was issued")
    garment = get_garment(db, str(issue["garment_code"]))
    charge = int(garment["replacement_cents"])
    db.execute(
        "UPDATE factory_issues SET status = 'lost', returned_on = ?, charge_cents = ? WHERE id = ?",
        (lost_on.isoformat(), charge, issue["id"]),
    )
    db.execute("UPDATE factory_garments SET status = 'lost' WHERE id = ?", (garment["id"],))
    audit_row(
        db,
        actor,
        "factory_issue.lost",
        "factory_issue",
        int(issue["id"]),
        {"code": code, "charge_cents": charge},
    )
    return get_issue(db, code)


def overdue_issues(db: Database, as_of: str, plant_code: str | None = None) -> list[Row]:
    """Open issues past their due-back date, worst first."""
    day = v.parse_date(as_of, "as of date")
    rows = db.query(
        f"{_SELECT} JOIN factory_workers wp ON wp.id = x.worker_id"
        " JOIN factory_plants p ON p.id = wp.plant_id"
        " WHERE x.status = 'issued' AND x.due_back_on < ?"
        " AND (? IS NULL OR p.code = ?) ORDER BY x.due_back_on, x.code",
        (day.isoformat(), plant_code or None, plant_code or None),
    )
    for row in rows:
        row["days_overdue"] = (day - v.parse_date(str(row["due_back_on"]), "due back")).days
    return rows
