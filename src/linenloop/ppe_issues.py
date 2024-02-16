"""PPE issue and return: who holds what, since when, in what state.

Issuing is refused, not warned, when the asset is expired, overdue
for inspection, quarantined, already issued, or the wearer has left
or belongs to another customer than the requirement scope implies.
A return records condition; a damaged return quarantines the asset
instead of putting it back into stock for the next wearer.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop import workwear_common as w
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.ppe_assets import get_asset
from linenloop.records import ensure_new_code, fetch_by_code, list_select
from linenloop.uniforms import get_wearer

ISSUE_STATUSES = ("issued", "returned", "lost", "retired")
RETURN_CONDITIONS = ("serviceable", "damaged", "contaminated", "expired")

_SELECT = (
    "SELECT i.*, a.code AS asset_code, cat.code AS category_code,"
    " wr.code AS wearer_code, wr.customer_id AS wearer_customer_id"
    " FROM ppe_issues i"
    " JOIN ppe_assets a ON a.id = i.asset_id"
    " JOIN ppe_categories cat ON cat.id = a.category_id"
    " JOIN wearers wr ON wr.id = i.wearer_id"
)


@mutation
def issue_asset(
    db: Database,
    actor: str,
    code: str,
    asset_code: str,
    wearer_code: str,
    issued_on: str,
    due_back_on: str | None = None,
) -> Row:
    """Issue one asset to one wearer on a stated date.

    The issue date is explicit (never "today" by default) so a
    back-dated paper record enters as what it is, and expiry /
    inspection checks are judged at that date.
    """
    code = v.require_code(code)
    ensure_new_code(db, "ppe_issues", code, "PPE issue")
    asset = get_asset(db, asset_code)
    wearer = w.active_wearer(db, wearer_code)
    issued = w.parse_day(issued_on, "issued date")
    due = w.optional_day(due_back_on, "due back date")
    if due is not None:
        w.check_date_order(issued, due, "issued date", "due back date")
    if asset["status"] != "in_stock":
        raise StateError(f"asset {asset_code} is {asset['status']}, not in stock")
    if str(asset["expires_on"]) < issued.isoformat():
        raise StateError(
            f"asset {asset_code} expired on {asset['expires_on']}; expired PPE is never issued"
        )
    if str(asset["next_inspection_on"]) < issued.isoformat():
        raise StateError(
            f"asset {asset_code} was due inspection on"
            f" {asset['next_inspection_on']}; inspect before issuing"
        )
    if str(asset["manufactured_on"]) > issued.isoformat():
        raise StateError(
            f"asset {asset_code} was manufactured on {asset['manufactured_on']},"
            " after the issue date"
        )
    open_issue = db.query_one(
        "SELECT code FROM ppe_issues WHERE asset_id = ? AND status = 'issued'",
        (asset["id"],),
    )
    if open_issue is not None:
        raise ConflictError(f"asset {asset_code} is already issued on {open_issue['code']}")
    cursor = db.execute(
        "INSERT INTO ppe_issues (code, asset_id, wearer_id, issued_on,"
        " due_back_on, issued_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            asset["id"],
            wearer["id"],
            issued.isoformat(),
            due.isoformat() if due else None,
            actor,
            utc_now(),
        ),
    )
    db.execute("UPDATE ppe_assets SET status = 'issued' WHERE id = ?", (asset["id"],))
    db.audit(
        actor,
        "ppe_issue.issue",
        "ppe_issue",
        int(cursor.lastrowid or 0),
        {"code": code, "asset": asset_code, "wearer": wearer_code},
    )
    return get_issue(db, code)


def get_issue(db: Database, code: str) -> Row:
    return fetch_by_code(db, _SELECT + " WHERE i.code = ?", code, "PPE issue", "issue code")


@mutation
def return_asset(
    db: Database,
    actor: str,
    code: str,
    returned_on: str,
    condition: str,
    note: str = "",
) -> Row:
    """Close an open issue; the condition decides the asset's next state.

    Serviceable returns to stock. Damaged or contaminated goes to
    quarantine pending inspection. Expired retires the asset. None
    of these is inferred from the date: the operator states the
    condition they observed.
    """
    condition = v.require_choice(condition, RETURN_CONDITIONS, "return condition")
    issue = get_issue(db, code)
    if issue["status"] != "issued":
        raise StateError(f"issue {code} is already {issue['status']}")
    returned = w.parse_day(returned_on, "returned date")
    w.check_date_order(
        w.parse_day(str(issue["issued_on"]), "issued date"),
        returned,
        "issued date",
        "returned date",
    )
    asset_status = {
        "serviceable": "in_stock",
        "damaged": "quarantined",
        "contaminated": "quarantined",
        "expired": "retired",
    }[condition]
    db.execute(
        "UPDATE ppe_issues SET status = 'returned', returned_on = ?,"
        " return_condition = ? WHERE id = ?",
        (returned.isoformat(), condition, issue["id"]),
    )
    db.execute(
        "UPDATE ppe_assets SET status = ?, condition_note = ? WHERE id = ?",
        (asset_status, v.optional_text(note, "condition note"), issue["asset_id"]),
    )
    db.audit(
        actor,
        "ppe_issue.return",
        "ppe_issue",
        int(issue["id"]),
        {"code": code, "condition": condition, "asset_status": asset_status},
    )
    return get_issue(db, code)


def list_issues(
    db: Database,
    wearer_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, ISSUE_STATUSES)
    if wearer_code is not None:
        get_wearer(db, wearer_code)
    return list_select(db, _SELECT, "i.code", limit, ("wr.code", wearer_code), ("i.status", status))


def overdue_issues(db: Database, as_of: str) -> list[Row]:
    """Open issues past their due-back date, with days overdue.

    Issues with no due-back date are not overdue and not listed:
    open-ended issue is a stated choice, not a missed deadline.
    """
    day = w.parse_day(as_of, "as of")
    rows = db.query(
        _SELECT + " WHERE i.status = 'issued' AND i.due_back_on IS NOT NULL"
        " AND i.due_back_on < ? ORDER BY i.due_back_on, i.code",
        (day.isoformat(),),
    )
    for row in rows:
        row["days_overdue"] = (day - w.parse_day(str(row["due_back_on"]), "due")).days
    return rows


def wearer_holdings(db: Database, wearer_code: str) -> list[Row]:
    """Everything a wearer currently holds, valid or not.

    Compliance decides validity; this is the plain holding list an
    operator checks at the locker door.
    """
    wearer = get_wearer(db, wearer_code)
    return db.query(
        _SELECT + " WHERE i.wearer_id = ? AND i.status = 'issued' ORDER BY cat.code, a.code",
        (wearer["id"],),
    )
