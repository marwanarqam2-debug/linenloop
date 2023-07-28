"""Corporate insurance policies: cover, premiums and the renewal pipeline.

These are the company's own policies (property, liability, fleet,
business interruption and the like), not the customer loss claims in
:mod:`linenloop.claims`. A policy carries its cover limit, excess and
annual premium in USD cents, its term, and a renewal due date ahead of
expiry; renewing creates the successor policy linked to its
predecessor so premium movement is visible year on year. The pipeline
report stages live policies by days to renewal so nothing lapses
because a date sat in a drawer.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.records import check_transition, ensure_new_code, fetch_by_code, optional_where
from linenloop.risk_common import as_of_date, optional_plant_id, percent

POLICY_KINDS = (
    "property",
    "liability",
    "fleet",
    "business_interruption",
    "equipment",
    "cyber",
    "other",
)
POLICY_STATUSES = ("draft", "active", "expired", "cancelled", "renewed")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "cancelled"),
    "active": ("expired", "cancelled", "renewed"),
    "expired": (),
    "cancelled": (),
    "renewed": (),
}
_SELECT = (
    "SELECT pol.*, p.code AS plant_code, prev.code AS renewed_from_code"
    " FROM insurance_policies pol LEFT JOIN plants p ON p.id = pol.plant_id"
    " LEFT JOIN insurance_policies prev ON prev.id = pol.renewed_from_id"
)


def _check_terms(
    cover: int, excess: int, premium: int, starts: date, ends: date, renewal_due: date
) -> None:
    v.require_int(cover, "cover limit", 1, 100000000000)
    v.require_int(excess, "excess", 0, 100000000000)
    v.require_int(premium, "premium", 0, 100000000000)
    if excess > cover:
        raise ConflictError("the excess cannot exceed the cover limit")
    if ends <= starts:
        raise ConflictError("policy end date must be after its start date")
    if renewal_due > ends:
        raise ConflictError("renewal must fall due on or before the policy end date")


@mutation
def add_policy(
    db: Database,
    actor: str,
    code: str,
    kind: str,
    insurer: str,
    cover_limit_cents: int,
    premium_cents: int,
    starts_on: str,
    ends_on: str,
    excess_cents: int = 0,
    renewal_due_on: str | None = None,
    policy_number: str = "",
    broker: str = "",
    plant_code: str | None = None,
    notes: str = "",
) -> Row:
    code = v.require_code(code, "policy code")
    starts = v.parse_date(starts_on, "start date")
    ends = v.parse_date(ends_on, "end date")
    renewal_due = v.parse_date(renewal_due_on, "renewal due date") if renewal_due_on else ends
    _check_terms(cover_limit_cents, excess_cents, premium_cents, starts, ends, renewal_due)
    ensure_new_code(db, "insurance_policies", code, "policy")
    cursor = db.execute(
        "INSERT INTO insurance_policies (code, kind, insurer, policy_number, broker, plant_id,"
        " cover_limit_cents, excess_cents, premium_cents, starts_on, ends_on, renewal_due_on,"
        " notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            v.require_choice(kind, POLICY_KINDS, "policy kind"),
            v.require_text(insurer, "insurer", 120),
            v.optional_text(policy_number, "policy number", 80),
            v.optional_text(broker, "broker", 120),
            optional_plant_id(db, plant_code),
            cover_limit_cents,
            excess_cents,
            premium_cents,
            starts.isoformat(),
            ends.isoformat(),
            renewal_due.isoformat(),
            v.optional_text(notes, "notes", 1000),
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "insurance.policy_add",
        "insurance_policy",
        int(cursor.lastrowid or 0),
        {"code": code, "kind": kind},
    )
    return get_policy(db, code)


def get_policy(db: Database, code: str) -> Row:
    return fetch_by_code(db, f"{_SELECT} WHERE pol.code = ?", code, "policy", "policy code")


def list_policies(
    db: Database,
    status: str | None = None,
    kind: str | None = None,
    plant_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, POLICY_STATUSES)
    if kind is not None:
        kind = v.require_choice(kind, POLICY_KINDS, "policy kind")
    where, params = optional_where(
        ("pol.status", status), ("pol.kind", kind), ("p.code", plant_code)
    )
    return db.query(f"{_SELECT}{where} ORDER BY pol.ends_on, pol.code LIMIT ?", (*params, limit))


@mutation
def set_policy_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, POLICY_STATUSES, "status")
    if status == "renewed":
        raise StateError("use the renew command to mark a policy renewed")
    policy = get_policy(db, code)
    check_transition(str(policy["status"]), status, _TRANSITIONS, "policy", code)
    db.execute("UPDATE insurance_policies SET status = ? WHERE id = ?", (status, policy["id"]))
    db.audit(
        actor,
        "insurance.policy_status",
        "insurance_policy",
        int(policy["id"]),
        {"code": code, "to": status},
    )
    return get_policy(db, code)


@mutation
def renew_policy(
    db: Database,
    actor: str,
    code: str,
    new_code: str,
    premium_cents: int,
    starts_on: str,
    ends_on: str,
    cover_limit_cents: int | None = None,
    excess_cents: int | None = None,
    renewal_due_on: str | None = None,
    insurer: str | None = None,
    policy_number: str = "",
) -> Row:
    """Create the successor policy and mark this one renewed, atomically."""
    policy = get_policy(db, code)
    if policy["status"] not in ("active", "expired"):
        raise StateError(f"policy {code} is {policy['status']}; it cannot be renewed")
    new_code = v.require_code(new_code, "policy code")
    starts = v.parse_date(starts_on, "start date")
    ends = v.parse_date(ends_on, "end date")
    renewal_due = v.parse_date(renewal_due_on, "renewal due date") if renewal_due_on else ends
    cover = cover_limit_cents if cover_limit_cents is not None else int(policy["cover_limit_cents"])
    excess = excess_cents if excess_cents is not None else int(policy["excess_cents"])
    _check_terms(cover, excess, premium_cents, starts, ends, renewal_due)
    if starts.isoformat() < str(policy["starts_on"]):
        raise ConflictError("the renewed term cannot start before the current term")
    ensure_new_code(db, "insurance_policies", new_code, "policy")
    cursor = db.execute(
        "INSERT INTO insurance_policies (code, kind, insurer, policy_number, broker, plant_id,"
        " cover_limit_cents, excess_cents, premium_cents, starts_on, ends_on, renewal_due_on,"
        " status, renewed_from_id, notes, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)",
        (
            new_code,
            policy["kind"],
            v.require_text(insurer, "insurer", 120) if insurer else policy["insurer"],
            v.optional_text(policy_number, "policy number", 80),
            policy["broker"],
            policy["plant_id"],
            cover,
            excess,
            premium_cents,
            starts.isoformat(),
            ends.isoformat(),
            renewal_due.isoformat(),
            policy["id"],
            policy["notes"],
            utc_now(),
        ),
    )
    if policy["status"] == "active":
        db.execute("UPDATE insurance_policies SET status = 'renewed' WHERE id = ?", (policy["id"],))
    db.audit(
        actor,
        "insurance.policy_renew",
        "insurance_policy",
        int(cursor.lastrowid or 0),
        {"code": new_code, "renewed_from": code, "premium_cents": premium_cents},
    )
    return get_policy(db, new_code)


def renewal_pipeline(db: Database, as_of: str | None = None, within_days: int = 90) -> list[Row]:
    """Active policies by renewal urgency, with premium movement if renewed before."""
    v.require_int(within_days, "within days", 0, 3650)
    day = as_of_date(as_of)
    rows = db.query(
        "SELECT pol.code, pol.kind, pol.insurer, pol.ends_on, pol.renewal_due_on,"
        " pol.premium_cents, pol.cover_limit_cents, p.code AS plant_code,"
        " prev.premium_cents AS previous_premium_cents"
        " FROM insurance_policies pol LEFT JOIN plants p ON p.id = pol.plant_id"
        " LEFT JOIN insurance_policies prev ON prev.id = pol.renewed_from_id"
        " WHERE pol.status = 'active' AND pol.renewal_due_on <= date(?, ?)"
        " ORDER BY pol.renewal_due_on, pol.code",
        (day.isoformat(), f"+{within_days} days"),
    )
    for row in rows:
        due = date.fromisoformat(str(row["renewal_due_on"]))
        ends = date.fromisoformat(str(row["ends_on"]))
        days = (due - day).days
        row["days_to_renewal"] = days
        row["days_to_expiry"] = (ends - day).days
        row["stage"] = (
            "overdue"
            if days < 0
            else "due_30"
            if days <= 30
            else "due_60"
            if days <= 60
            else "due_90"
            if days <= 90
            else "scheduled"
        )
        previous = row["previous_premium_cents"]
        row["premium_change_percent"] = (
            percent(int(row["premium_cents"]) - int(previous), int(previous)) if previous else None
        )
    return rows


def cover_summary(db: Database, as_of: str | None = None) -> list[Row]:
    """Active cover and premium by kind on a date; gaps show as missing kinds."""
    day = as_of_date(as_of)
    rows = db.query(
        "SELECT kind, COUNT(*) AS policies, SUM(cover_limit_cents) AS cover_limit_cents,"
        " SUM(premium_cents) AS premium_cents, MIN(ends_on) AS earliest_expiry"
        " FROM insurance_policies WHERE status = 'active'"
        " AND starts_on <= ? AND ends_on >= ? GROUP BY kind ORDER BY kind",
        (day.isoformat(), day.isoformat()),
    )
    present = {str(row["kind"]) for row in rows}
    for kind in POLICY_KINDS:
        if kind not in present:
            rows.append(
                {
                    "kind": kind,
                    "policies": 0,
                    "cover_limit_cents": 0,
                    "premium_cents": 0,
                    "earliest_expiry": None,
                }
            )
    return sorted(rows, key=lambda row: str(row["kind"]))
