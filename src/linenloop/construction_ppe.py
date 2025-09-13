"""PPE-for-trades checks and latest-check compliance.

One kind per check with an expiry; compliance is the latest check
per worker, so a later fail overrides an earlier pass and a worker
never checked is non-compliant, not invisible.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.construction_common import PPE_KINDS, create_row, fetch_coded, stamp
from linenloop.construction_sites import get_worker
from linenloop.db import Database, Row, mutation
from linenloop.errors import ValidationError

_PPE_SELECT = (
    "SELECT x.*, w.code AS worker_code FROM construction_ppe_checks x"
    " JOIN construction_workers w ON w.id = x.worker_id"
)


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
