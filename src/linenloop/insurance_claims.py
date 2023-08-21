"""Corporate insurance claims: the company claiming on its own policies.

Distinct from :mod:`linenloop.claims`, where a customer claims against
the business for lost or damaged linen. Here the business claims
against its insurer: a claim is opened against a policy that was in
force on the day of the loss, notified, assessed with a reserve, and
settled with paid and recovered amounts. Paid plus reserve may not
exceed the policy cover limit, and the excess the business bears is
recorded explicitly rather than netted away.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.insurance_policies import get_policy
from linenloop.records import check_transition, ensure_new_code, fetch_by_code, optional_where
from linenloop.risk_common import linked_id

CORP_CLAIM_KINDS = (
    "property_damage",
    "liability",
    "fleet",
    "business_interruption",
    "equipment_breakdown",
    "cyber",
    "other",
)
CORP_CLAIM_STATUSES = ("opened", "notified", "assessing", "settled", "rejected", "withdrawn")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "opened": ("notified", "withdrawn"),
    "notified": ("assessing", "settled", "rejected", "withdrawn"),
    "assessing": ("settled", "rejected", "withdrawn"),
    "settled": (),
    "rejected": (),
    "withdrawn": (),
}
_SELECT = (
    "SELECT cc.*, pol.code AS policy_code, pol.kind AS policy_kind,"
    " pol.cover_limit_cents AS cover_limit_cents, pol.excess_cents AS policy_excess_cents,"
    " i.code AS incident_code, fa.code AS fixed_asset_code"
    " FROM corporate_insurance_claims cc"
    " JOIN insurance_policies pol ON pol.id = cc.policy_id"
    " LEFT JOIN incidents i ON i.id = cc.incident_id"
    " LEFT JOIN fixed_assets fa ON fa.id = cc.fixed_asset_id"
)


def _decorate(row: Row) -> Row:
    incurred = int(row["paid_cents"]) + int(row["reserve_cents"]) - int(row["recovered_cents"])
    row["incurred_cents"] = incurred
    row["outstanding_cents"] = int(row["claimed_cents"]) - int(row["paid_cents"])
    return row


@mutation
def open_corp_claim(
    db: Database,
    actor: str,
    code: str,
    policy_code: str,
    kind: str,
    claimed_cents: int,
    occurred_on: str,
    description: str = "",
    incident_code: str | None = None,
    fixed_asset_code: str | None = None,
) -> Row:
    code = v.require_code(code, "claim code")
    policy = get_policy(db, policy_code)
    occurred = v.parse_date(occurred_on, "occurred date")
    if not str(policy["starts_on"]) <= occurred.isoformat() <= str(policy["ends_on"]):
        raise ConflictError(
            f"loss on {occurred.isoformat()} falls outside policy {policy_code} term"
            f" {policy['starts_on']}..{policy['ends_on']}"
        )
    if policy["status"] in ("draft", "cancelled"):
        raise StateError(f"policy {policy_code} is {policy['status']}; claims cannot be opened")
    v.require_int(claimed_cents, "claimed amount", 1, 100000000000)
    if claimed_cents > int(policy["cover_limit_cents"]):
        raise ConflictError(
            f"claimed {claimed_cents} exceeds the policy cover limit {policy['cover_limit_cents']}"
        )
    ensure_new_code(db, "corporate_insurance_claims", code, "corporate claim")
    cursor = db.execute(
        "INSERT INTO corporate_insurance_claims (code, policy_id, incident_id, fixed_asset_id,"
        " kind, description, occurred_on, claimed_cents, excess_applied_cents, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            policy["id"],
            linked_id(db, "incidents", incident_code, "incident"),
            linked_id(db, "fixed_assets", fixed_asset_code, "fixed asset"),
            v.require_choice(kind, CORP_CLAIM_KINDS, "claim kind"),
            v.optional_text(description, "description", 2000),
            occurred.isoformat(),
            claimed_cents,
            min(int(policy["excess_cents"]), claimed_cents),
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "insurance.claim_open",
        "corporate_insurance_claim",
        int(cursor.lastrowid or 0),
        {"code": code, "policy": policy_code},
    )
    return get_corp_claim(db, code)


def get_corp_claim(db: Database, code: str) -> Row:
    return _decorate(
        fetch_by_code(db, f"{_SELECT} WHERE cc.code = ?", code, "corporate claim", "claim code")
    )


def list_corp_claims(
    db: Database,
    status: str | None = None,
    policy_code: str | None = None,
    kind: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, CORP_CLAIM_STATUSES)
    if kind is not None:
        kind = v.require_choice(kind, CORP_CLAIM_KINDS, "claim kind")
    where, params = optional_where(
        ("cc.status", status), ("pol.code", policy_code), ("cc.kind", kind)
    )
    rows = db.query(f"{_SELECT}{where} ORDER BY cc.occurred_on, cc.code LIMIT ?", (*params, limit))
    return [_decorate(row) for row in rows]


@mutation
def notify_corp_claim(
    db: Database, actor: str, code: str, reported_on: str, insurer_reference: str
) -> Row:
    claim = get_corp_claim(db, code)
    check_transition(str(claim["status"]), "notified", _TRANSITIONS, "corporate claim", code)
    reported = v.parse_date(reported_on, "reported date")
    if reported.isoformat() < str(claim["occurred_on"]):
        raise ConflictError("a claim cannot be reported before the loss occurred")
    db.execute(
        "UPDATE corporate_insurance_claims SET status = 'notified', reported_on = ?,"
        " insurer_reference = ? WHERE id = ?",
        (reported.isoformat(), v.require_text(insurer_reference, "insurer reference"), claim["id"]),
    )
    db.audit(
        actor,
        "insurance.claim_notify",
        "corporate_insurance_claim",
        int(claim["id"]),
        {"code": code},
    )
    return get_corp_claim(db, code)


@mutation
def set_reserve(db: Database, actor: str, code: str, reserve_cents: int) -> Row:
    """Set the outstanding reserve; paid + reserve stays within cover."""
    claim = get_corp_claim(db, code)
    if claim["status"] not in ("notified", "assessing"):
        raise StateError(
            f"claim {code} is {claim['status']}; reserves are set while notified/assessing"
        )
    v.require_int(reserve_cents, "reserve", 0, 100000000000)
    if int(claim["paid_cents"]) + reserve_cents > int(claim["cover_limit_cents"]):
        raise ConflictError("paid plus reserve would exceed the policy cover limit")
    db.execute(
        "UPDATE corporate_insurance_claims SET status = 'assessing', reserve_cents = ?"
        " WHERE id = ?",
        (reserve_cents, claim["id"]),
    )
    db.audit(
        actor,
        "insurance.claim_reserve",
        "corporate_insurance_claim",
        int(claim["id"]),
        {"code": code, "reserve_cents": reserve_cents},
    )
    return get_corp_claim(db, code)


@mutation
def record_payment(
    db: Database, actor: str, code: str, paid_cents: int, recovered_cents: int = 0
) -> Row:
    """Record cumulative paid/recovered amounts on an open claim."""
    claim = get_corp_claim(db, code)
    if claim["status"] not in ("notified", "assessing"):
        raise StateError(f"claim {code} is {claim['status']}; payments need an open claim")
    v.require_int(paid_cents, "paid amount", 0, 100000000000)
    v.require_int(recovered_cents, "recovered amount", 0, 100000000000)
    if paid_cents > int(claim["claimed_cents"]):
        raise ConflictError("paid amount cannot exceed the amount claimed")
    if recovered_cents > paid_cents:
        raise ConflictError("recoveries cannot exceed amounts paid")
    if paid_cents + int(claim["reserve_cents"]) > int(claim["cover_limit_cents"]):
        raise ConflictError("paid plus reserve would exceed the policy cover limit")
    db.execute(
        "UPDATE corporate_insurance_claims SET paid_cents = ?, recovered_cents = ? WHERE id = ?",
        (paid_cents, recovered_cents, claim["id"]),
    )
    db.audit(
        actor,
        "insurance.claim_payment",
        "corporate_insurance_claim",
        int(claim["id"]),
        {"code": code, "paid_cents": paid_cents, "recovered_cents": recovered_cents},
    )
    return get_corp_claim(db, code)


@mutation
def settle_corp_claim(
    db: Database,
    actor: str,
    code: str,
    paid_cents: int,
    closed_on: str,
    recovered_cents: int | None = None,
) -> Row:
    claim = get_corp_claim(db, code)
    check_transition(str(claim["status"]), "settled", _TRANSITIONS, "corporate claim", code)
    closed = v.parse_date(closed_on, "closed date")
    if closed.isoformat() < str(claim["occurred_on"]):
        raise ConflictError("a claim cannot settle before the loss occurred")
    recovered = int(claim["recovered_cents"]) if recovered_cents is None else recovered_cents
    v.require_int(paid_cents, "paid amount", 0, 100000000000)
    v.require_int(recovered, "recovered amount", 0, 100000000000)
    if paid_cents > int(claim["claimed_cents"]):
        raise ConflictError("settlement cannot exceed the amount claimed")
    if recovered > paid_cents:
        raise ConflictError("recoveries cannot exceed amounts paid")
    db.execute(
        "UPDATE corporate_insurance_claims SET status = 'settled', paid_cents = ?,"
        " recovered_cents = ?, reserve_cents = 0, closed_on = ? WHERE id = ?",
        (paid_cents, recovered, closed.isoformat(), claim["id"]),
    )
    db.audit(
        actor,
        "insurance.claim_settle",
        "corporate_insurance_claim",
        int(claim["id"]),
        {"code": code, "paid_cents": paid_cents},
    )
    return get_corp_claim(db, code)


@mutation
def close_corp_claim(db: Database, actor: str, code: str, status: str, closed_on: str) -> Row:
    """Reject or withdraw a claim, clearing its reserve."""
    status = v.require_choice(status, CORP_CLAIM_STATUSES, "status")
    if status not in ("rejected", "withdrawn"):
        raise StateError(f"use the dedicated command to move a claim to {status}")
    claim = get_corp_claim(db, code)
    check_transition(str(claim["status"]), status, _TRANSITIONS, "corporate claim", code)
    closed = v.parse_date(closed_on, "closed date")
    if closed.isoformat() < str(claim["occurred_on"]):
        raise ConflictError("a claim cannot close before the loss occurred")
    db.execute(
        "UPDATE corporate_insurance_claims SET status = ?, reserve_cents = 0, closed_on = ?"
        " WHERE id = ?",
        (status, closed.isoformat(), claim["id"]),
    )
    db.audit(
        actor,
        "insurance.claim_close",
        "corporate_insurance_claim",
        int(claim["id"]),
        {"code": code, "to": status},
    )
    return get_corp_claim(db, code)
