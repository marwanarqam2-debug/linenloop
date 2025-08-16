"""Garment issues per worker code, exchange cadence, PPE checks.

An issue books whole garments to a worker code at the item's rental
charge, snapshotted with its replacement value and the soil-class
surcharge. The due date is the site exchange cadence from issue.
Returns may be partial; each return prices its own slice exactly --
base for the pieces back, the soil surcharge on that base, a late
piece-day charge capped at the base, and replacement value for
pieces declared lost -- so the issue charge is always the sum of
its named components. Contaminated soil is refused to a worker
whose PPE profile is not respirator: decon laundry starts with the
person wearing it.

PPE checks record one kind per check with an expiry; compliance is
the latest check per worker, so a later fail overrides an earlier
pass and a worker never checked is non-compliant, not invisible.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.construction_common import (
    PPE_KINDS,
    SOIL_SURCHARGE_BPS,
    audit_row,
    bps_share,
    ceil_div,
    create_row,
    fetch_coded,
    item_row,
    list_rows,
    require_count,
    require_soil,
    shift_days,
    stamp,
)
from linenloop.construction_sites import get_site, get_worker
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError

ISSUE_STATUSES = ("issued", "partial", "returned")

_SELECT = (
    "SELECT x.*, w.code AS worker_code, c.code AS crew_code,"
    " s.code AS site_code, i.code AS item_code"
    " FROM construction_garment_issues x"
    " JOIN construction_workers w ON w.id = x.worker_id"
    " JOIN construction_crews c ON c.id = w.crew_id"
    " JOIN construction_sites s ON s.id = c.site_id"
    " JOIN items i ON i.id = x.item_id"
)
_PPE_SELECT = (
    "SELECT x.*, w.code AS worker_code FROM construction_ppe_checks x"
    " JOIN construction_workers w ON w.id = x.worker_id"
)


@mutation
def issue_garments(
    db: Database,
    actor: str,
    code: str,
    worker_code: str,
    item_code: str,
    quantity: int,
    issued_on: str,
    *,
    soil_class: str = "",
) -> Row:
    code = v.require_code(code, "garment issue code")
    issued = v.parse_date(issued_on, "issue date")
    pieces = require_count(quantity, "garment quantity", 1)
    worker = get_worker(db, worker_code)
    if str(worker["status"]) != "active":
        raise ConflictError(f"worker {worker_code} is {worker['status']}, not active")
    site = get_site(db, str(worker["site_code"]))
    if str(site["status"]) != "active":
        raise ConflictError(f"construction site {site['code']} is {site['status']}, not active")
    soil = require_soil(soil_class or str(site["soil_class"]))
    if soil == "contaminated" and str(worker["ppe_profile"]) != "respirator":
        raise ConflictError(
            f"worker {worker_code} has PPE profile {worker['ppe_profile']};"
            " contaminated soil needs a respirator profile"
        )
    item = item_row(db, item_code)
    due = shift_days(issued, int(site["exchange_cadence_days"]))
    create_row(
        db,
        actor,
        "construction_garment_issues",
        "construction_garment_issue",
        "garment issue",
        {
            "code": code,
            "worker_id": int(worker["id"]),
            "item_id": int(item["id"]),
            "quantity": pieces,
            "soil_class": soil,
            "surcharge_bps": SOIL_SURCHARGE_BPS[soil],
            "unit_charge_cents": int(item["rental_cents"]),
            "replacement_cents": int(item["replacement_cents"]),
            "issued_on": issued.isoformat(),
            "due_on": due.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_issue(db, code)


def get_issue(db: Database, code: str) -> Row:
    return fetch_coded(db, _SELECT, code, "garment issue")


def list_issues(
    db: Database,
    status: str | None = None,
    worker_code: str | None = None,
    site_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, ISSUE_STATUSES)
    return list_rows(
        db,
        _SELECT,
        "x.due_on, x.code",
        limit,
        ("x.status", cleaned),
        ("w.code", worker_code or None),
        ("s.code", site_code or None),
    )


@mutation
def return_garments(
    db: Database,
    actor: str,
    code: str,
    returned_on: str,
    returned_quantity: int,
    *,
    lost_quantity: int = 0,
) -> Row:
    day = v.parse_date(returned_on, "return date")
    returned = require_count(returned_quantity, "returned quantity", 0)
    lost = require_count(lost_quantity, "lost quantity", 0)
    if returned + lost == 0:
        raise ValidationError("a return must bring back or declare lost at least one piece")
    issue = get_issue(db, code)
    if str(issue["status"]) not in ("issued", "partial"):
        raise StateError(f"garment issue {code} is {issue['status']}; nothing is out")
    if day < date.fromisoformat(str(issue["issued_on"])):
        raise ValidationError("return date must not be before the issue date")
    outstanding = (
        int(issue["quantity"]) - int(issue["returned_quantity"]) - int(issue["lost_quantity"])
    )
    if returned + lost > outstanding:
        raise ConflictError(
            f"garment issue {code} has {outstanding} piece(s) out;"
            f" cannot return {returned} and lose {lost}"
        )
    unit = int(issue["unit_charge_cents"])
    base = returned * unit
    surcharge = bps_share(base, int(issue["surcharge_bps"]))
    late_days = max(0, (day - date.fromisoformat(str(issue["due_on"]))).days)
    # A tenth of the unit charge per late piece-day, capped at base.
    late = min(base, late_days * returned * ceil_div(unit, 10)) if unit else 0
    lost_cents = lost * int(issue["replacement_cents"])
    new_returned = int(issue["returned_quantity"]) + returned
    new_lost = int(issue["lost_quantity"]) + lost
    closed = new_returned + new_lost == int(issue["quantity"])
    db.execute(
        "UPDATE construction_garment_issues SET returned_quantity = ?,"
        " lost_quantity = ?, returned_on = ?, late_days = ?,"
        " base_cents = base_cents + ?, surcharge_cents = surcharge_cents + ?,"
        " lost_cents = lost_cents + ?, late_cents = late_cents + ?,"
        " charge_cents = charge_cents + ?, status = ? WHERE id = ?",
        (
            new_returned,
            new_lost,
            day.isoformat(),
            max(int(issue["late_days"]), late_days),
            base,
            surcharge,
            lost_cents,
            late,
            base + surcharge + lost_cents + late,
            "returned" if closed else "partial",
            issue["id"],
        ),
    )
    audit_row(
        db,
        actor,
        "construction_garment_issue.return",
        "construction_garment_issue",
        int(issue["id"]),
        {
            "code": code,
            "returned": returned,
            "lost": lost,
            "late_days": late_days,
            "charge_cents": base + surcharge + lost_cents + late,
        },
    )
    return get_issue(db, code)


def exchange_due(
    db: Database, as_of: str, site_code: str | None = None, limit: int = 500
) -> list[Row]:
    """Open issues past their exchange due date, most overdue first."""
    day = v.parse_date(as_of, "as of date")
    v.require_int(limit, "limit", 1, 10000)
    rows = db.query(
        _SELECT + " WHERE x.status IN ('issued', 'partial') AND x.due_on < ?"
        " AND (? IS NULL OR s.code = ?) ORDER BY x.due_on, x.code LIMIT ?",
        (day.isoformat(), site_code or None, site_code or None, limit),
    )
    for row in rows:
        row["days_overdue"] = (day - date.fromisoformat(str(row["due_on"]))).days
        row["outstanding"] = (
            int(row["quantity"]) - int(row["returned_quantity"]) - int(row["lost_quantity"])
        )
    return rows


@mutation
def record_ppe_check(
    db: Database,
    actor: str,
    code: str,
    worker_code: str,
    ppe_kind: str,
    checked_on: str,
    expires_on: str,
    result: str,
) -> Row:
    code = v.require_code(code, "PPE check code")
    checked = v.parse_date(checked_on, "PPE check date")
    expires = v.parse_date(expires_on, "PPE expiry date")
    if expires <= checked:
        raise ValidationError("PPE expiry date must be after the check date")
    worker = get_worker(db, worker_code)
    create_row(
        db,
        actor,
        "construction_ppe_checks",
        "construction_ppe_check",
        "PPE check",
        {
            "code": code,
            "worker_id": int(worker["id"]),
            "ppe_kind": v.require_choice(ppe_kind, PPE_KINDS, "PPE kind"),
            "checked_on": checked.isoformat(),
            "expires_on": expires.isoformat(),
            "result": v.require_choice(result, ("pass", "fail"), "PPE result"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return fetch_coded(db, _PPE_SELECT, code, "PPE check")


def ppe_compliance(db: Database, as_of: str, site_code: str | None = None) -> Row:
    """Latest-check compliance per active worker, in one query."""
    day = v.parse_date(as_of, "as of date").isoformat()
    rows = db.query(
        "SELECT w.code AS worker_code, c.code AS crew_code, s.code AS site_code,"
        " w.ppe_profile AS ppe_profile, pc.ppe_kind AS ppe_kind,"
        " pc.result AS result, pc.expires_on AS expires_on"
        " FROM construction_workers w"
        " JOIN construction_crews c ON c.id = w.crew_id"
        " JOIN construction_sites s ON s.id = c.site_id"
        " LEFT JOIN construction_ppe_checks pc ON pc.id = ("
        "  SELECT id FROM construction_ppe_checks"
        "  WHERE worker_id = w.id AND checked_on <= ?"
        "  ORDER BY checked_on DESC, id DESC LIMIT 1)"
        " WHERE w.status = 'active' AND (? IS NULL OR s.code = ?)"
        " ORDER BY w.code",
        (day, site_code or None, site_code or None),
    )
    noncompliant: list[Row] = []
    for row in rows:
        reason = ""
        if row["result"] is None:
            reason = "never_checked"
        elif str(row["result"]) != "pass":
            reason = "failed"
        elif str(row["expires_on"]) < day:
            reason = "expired"
        if reason:
            noncompliant.append({**row, "reason": reason})
    return {
        "as_of": day,
        "site_code": site_code or "",
        "workers": len(rows),
        "compliant": len(rows) - len(noncompliant),
        "noncompliant_count": len(noncompliant),
        "noncompliant": noncompliant,
    }
