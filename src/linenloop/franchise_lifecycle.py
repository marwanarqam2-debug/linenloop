"""Agreement lifecycle: renewal, termination, expiry reporting.

Split from :mod:`linenloop.franchise_agreements` (the contract and
its activation); the guards here read arrears and overdue findings
from the modules that own them.
"""

from __future__ import annotations

from datetime import date, timedelta

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.franchise_agreements import (
    _SELECT,
    _TERM_FIELDS,
    _TRANSITIONS,
    TERMINATION_KINDS,
    _insert,
    _validate_terms,
    arrears_count,
    get_agreement,
    open_overdue_findings,
)
from linenloop.franchise_common import add_months, day_after, parse_on, require_days
from linenloop.records import check_transition, ensure_new_code, record_status_change


@mutation
def renew_agreement(
    db: Database,
    actor: str,
    code: str,
    new_code: str,
    on: str,
    royalty_bps: int | None = None,
    marketing_bps: int | None = None,
    minimum_royalty_cents: int | None = None,
) -> Row:
    """Draft the renewal term starting the day after this term ends.

    Exercised inside the notice window (``on`` within ``notice_days``
    of expiry, not after it), with no arrears and no overdue
    major/critical findings. Terms carry forward unless an override
    is named; length is the contracted ``renewal_term_months``. The
    renewal stays a draft until signed/activated, which supersedes
    this agreement.
    """
    day = parse_on(on, "renewal date")
    new_code = v.require_code(new_code, "agreement code")
    row = get_agreement(db, code)
    if row["status"] != "active":
        raise StateError(f"agreement {code} is {row['status']}; only active agreements renew")
    ends = date.fromisoformat(str(row["ends_on"]))
    window_start = ends - timedelta(days=int(row["notice_days"]))
    if day < window_start or day > ends:
        raise StateError(f"renewal window for {code} is {window_start}..{ends}; {on} is outside it")
    if arrears_count(db, int(row["id"]), day):
        raise ConflictError(f"agreement {code} has arrears; clear them before renewal")
    if open_overdue_findings(db, int(row["id"]), day):
        raise ConflictError(
            f"agreement {code} has overdue major/critical findings; cure them before renewal"
        )
    carried = {field: row[field] for field in _TERM_FIELDS}
    carried.update(
        {
            "initial_fee_cents": 0,
            **{
                k: val
                for k, val in (
                    ("royalty_bps", royalty_bps),
                    ("marketing_bps", marketing_bps),
                    ("minimum_royalty_cents", minimum_royalty_cents),
                )
                if val is not None
            },
        }
    )
    terms = _validate_terms(carried)
    starts = day_after(ends)
    new_ends = add_months(starts, int(row["renewal_term_months"])) - timedelta(days=1)
    ensure_new_code(db, "franchise_agreements", new_code, "franchise agreement")
    agreement_id = _insert(
        db, actor, new_code, int(row["franchisee_id"]), int(row["id"]), starts, new_ends, terms
    )
    db.audit(
        actor,
        "franchise_agreement.renew",
        "franchise_agreement",
        agreement_id,
        {
            "code": new_code,
            "predecessor": code,
            "starts_on": starts.isoformat(),
            "ends_on": new_ends.isoformat(),
        },
    )
    return get_agreement(db, new_code)


@mutation
def terminate_agreement(
    db: Database,
    actor: str,
    code: str,
    kind: str,
    notice_given_on: str,
    effective_on: str,
    reason: str,
) -> Row:
    """Terminate with the guard its kind carries.

    Without cause needs the contracted notice between notice and
    effect; for cause needs an overdue major/critical finding or
    arrears at the notice date (cause on record, not asserted);
    mutual needs only the stated reason. Grants/assignments running
    past the effective date end on it, same transaction, counted in
    the audit detail.
    """
    kind = v.require_choice(kind, TERMINATION_KINDS, "termination kind")
    notice, effective = (
        parse_on(notice_given_on, "notice date"),
        parse_on(effective_on, "effective date"),
    )
    reason = v.require_text(reason, "termination reason")
    row = get_agreement(db, code)
    check_transition(str(row["status"]), "terminated", _TRANSITIONS, "franchise agreement", code)
    if effective < notice:
        raise ValidationError("effective date must not be before the notice date")
    if row["status"] != "draft":
        starts = date.fromisoformat(str(row["starts_on"]))
        ends = date.fromisoformat(str(row["ends_on"]))
        if not starts <= effective <= ends:
            raise ValidationError(
                f"effective date {effective_on} is outside the term {starts}..{ends}"
            )
        if kind == "without_cause" and (effective - notice).days < int(row["notice_days"]):
            raise StateError(
                f"without-cause termination needs {row['notice_days']} days' notice; "
                f"{notice_given_on}..{effective_on} is {(effective - notice).days}"
            )
        if kind == "for_cause" and not (
            open_overdue_findings(db, int(row["id"]), notice)
            or arrears_count(db, int(row["id"]), notice)
        ):
            raise StateError(
                f"agreement {code} has no overdue major/critical finding or "
                f"arrears at {notice_given_on}; for-cause needs cause on record"
            )
    ended = 0
    for table in ("franchise_territory_grants", "franchise_plant_assignments"):
        cursor = db.execute(
            f"UPDATE {table} SET status = 'ended', ended_on = ?, end_reason = ? "  # noqa: S608
            "WHERE agreement_id = ? AND status = 'active' AND COALESCE(ended_on, ends_on) > ?",
            (
                effective.isoformat(),
                f"agreement terminated: {reason}",
                row["id"],
                effective.isoformat(),
            ),
        )
        ended += cursor.rowcount if cursor.rowcount and cursor.rowcount > 0 else 0
    db.execute(
        "UPDATE franchise_agreements SET terminated_on = ?, termination_kind = ?, "
        "termination_reason = ? WHERE id = ?",
        (effective.isoformat(), kind, reason, row["id"]),
    )
    record_status_change(
        db,
        actor,
        "franchise_agreements",
        "franchise_agreement",
        code,
        row,
        "terminated",
        {
            "code": code,
            "from": row["status"],
            "to": "terminated",
            "kind": kind,
            "effective_on": effective.isoformat(),
            "grants_assignments_ended": ended,
        },
    )
    return get_agreement(db, code)


def expiring_agreements(db: Database, as_of: str, within_days: int) -> list[Row]:
    """Active agreements ending within the window, renewal or not."""
    day = parse_on(as_of, "as-of date")
    require_days(within_days, "within days", 0, 3650)
    rows = db.query(
        _SELECT + " WHERE a.status = 'active' AND a.ends_on >= ? AND a.ends_on <= ? "
        "ORDER BY a.ends_on, a.code",
        (day.isoformat(), (day + timedelta(days=within_days)).isoformat()),
    )
    for row in rows:
        renewal = db.query_one(
            "SELECT code FROM franchise_agreements WHERE predecessor_id = ? "
            "AND status IN ('draft', 'active') ORDER BY id DESC",
            (row["id"],),
        )
        row["days_left"] = (date.fromisoformat(str(row["ends_on"])) - day).days
        row["renewal_code"] = renewal["code"] if renewal else None
    return rows
