"""Student laundry credit accounts: a prepaid ledger, exact.

A student tops up credit and spends it on washes; the account is
the balance and the entries are its proof, each carrying the
balance it left behind so the ledger can be replayed cent by cent.
Balances never go negative -- a spend beyond the balance is
refused whole, never part-charged -- and every movement is a dated
entry with a reference, because a balance that changed without a
reason is indistinguishable from an error. Refunds return credit
for a wash that failed; waivers forgive past spending up to what
was actually spent and not yet waived, are reasoned, and need a
second person against whoever opened the account, since credit
created by forgiveness is money. Freezing stops movement without
destroying the balance; closing demands the balance be exactly
zero first, so no student's money evaporates into a status change.
One account per student per institution keeps the ledger singular.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.campus_common import CHILD_TABLES, party_code, require_cents
from linenloop.campus_institutions import get_institution
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    child_inserter,
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    require_second_person,
    stamp,
)

ACCOUNT_STATUSES = ("active", "frozen", "closed")
ENTRY_KINDS = ("topup", "spend", "refund", "waiver")
_ACCOUNT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("frozen", "closed"),
    "frozen": ("active", "closed"),
    "closed": (),
}
_ACCOUNT_SELECT = (
    "SELECT x.*, i.code AS institution_code FROM campus_credit_accounts x"
    " JOIN campus_institutions i ON i.id = x.institution_id"
)
_insert_entry = child_inserter(CHILD_TABLES)


@mutation
def open_account(
    db: Database,
    actor: str,
    code: str,
    institution_code: str,
    student_code: str,
    opened_on: str,
) -> Row:
    """Open a zero-balance credit account for one student."""
    institution = get_institution(db, institution_code)
    student = party_code(student_code, "student code")
    day = v.parse_date(opened_on, "opened date")
    existing = db.query_one(
        "SELECT code FROM campus_credit_accounts WHERE institution_id = ? AND student_code = ?",
        (institution["id"], student),
    )
    if existing:
        raise ConflictError(
            f"student {student} already holds account {existing['code']} at {institution_code}"
        )
    create_coded(
        db,
        actor,
        "campus_credit_accounts",
        "campus_credit_account",
        "credit account",
        {
            "code": v.require_code(code, "account code"),
            "institution_id": institution["id"],
            "student_code": student,
            "opened_on": day.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_account(db, code)


def get_account(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _ACCOUNT_SELECT, code, "credit account")


def list_accounts(
    db: Database,
    institution_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, ACCOUNT_STATUSES)
    institution_id: int | None = None
    if institution_code:
        institution_id = int(get_institution(db, institution_code)["id"])
    return list_select(
        db,
        _ACCOUNT_SELECT,
        "x.code",
        limit,
        ("x.institution_id", institution_id),
        ("x.status", cleaned),
    )


def account_detail(db: Database, code: str) -> Row:
    """One account with its entries and lifetime movement totals."""
    account = get_account(db, code)
    account["entries"] = db.query(
        "SELECT kind, amount_cents, balance_after_cents, entry_on,"
        " reference, reason, created_by FROM campus_credit_entries"
        " WHERE account_id = ? ORDER BY id",
        (account["id"],),
    )
    totals = {kind: 0 for kind in ENTRY_KINDS}
    for entry in account["entries"]:
        totals[str(entry["kind"])] += int(entry["amount_cents"])
    account["totals_cents"] = totals
    return account


def _move_money(
    db: Database,
    actor: str,
    code: str,
    kind: str,
    amount_cents: int,
    on: str,
    reference: str,
    reason: str = "",
) -> Row:
    """Apply one dated ledger movement; the balance proves itself."""
    account = get_account(db, code)
    if account["status"] != "active":
        raise StateError(f"account {code} is {account['status']}; credit cannot move")
    amount = require_cents(amount_cents, f"{kind} amount cents", 1)
    day = v.parse_date(on, "entry date")
    if day.isoformat() < str(account["opened_on"]):
        raise ValidationError(
            f"account {code} opened {account['opened_on']}; no entry may predate it ({on})"
        )
    balance = int(account["balance_cents"])
    new_balance = balance - amount if kind == "spend" else balance + amount
    if new_balance < 0:
        raise ConflictError(
            f"account {code} holds {balance} cents; spending {amount} would take it negative"
        )
    _insert_entry(
        db,
        "campus_credit_entries",
        {
            "account_id": account["id"],
            "kind": kind,
            "amount_cents": amount,
            "balance_after_cents": new_balance,
            "entry_on": day.isoformat(),
            "reference": v.optional_text(reference, "reference", 120),
            "reason": v.optional_text(reason, "reason", 500),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    db.execute(
        "UPDATE campus_credit_accounts SET balance_cents = ? WHERE id = ?",
        (new_balance, account["id"]),
    )
    audit_row(
        db,
        actor,
        f"campus_credit_account.{kind}",
        "campus_credit_account",
        int(account["id"]),
        {"code": code, "amount_cents": amount, "balance_cents": new_balance},
    )
    return get_account(db, code)


@mutation
def top_up(
    db: Database, actor: str, code: str, amount_cents: int, on: str, reference: str = ""
) -> Row:
    """Add prepaid credit; the reference names the payment."""
    return _move_money(db, actor, code, "topup", amount_cents, on, reference)


@mutation
def spend(
    db: Database, actor: str, code: str, amount_cents: int, on: str, reference: str = ""
) -> Row:
    """Spend credit on laundry, never beyond the balance."""
    return _move_money(db, actor, code, "spend", amount_cents, on, reference)


@mutation
def refund(
    db: Database, actor: str, code: str, amount_cents: int, on: str, reference: str = ""
) -> Row:
    """Return credit for a wash that failed, referenced to it."""
    return _move_money(db, actor, code, "refund", amount_cents, on, reference)


@mutation
def waive(db: Database, actor: str, code: str, amount_cents: int, on: str, reason: str) -> Row:
    """Forgive past spending, second-person and capped at spending.

    A waiver creates credit from nothing, so it is bounded by what
    the student actually spent and has not already had waived, and
    the account's opener may not grant it.
    """
    account = get_account(db, code)
    require_second_person(actor, str(account["created_by"]), f"account {code} waiver")
    cleaned_reason = v.require_text(reason, "waiver reason", 500)
    amount = require_cents(amount_cents, "waiver amount cents", 1)
    sums = db.query_one(
        "SELECT"
        " COALESCE(SUM(CASE WHEN kind = 'spend' THEN amount_cents ELSE 0 END), 0)"
        "   AS spent,"
        " COALESCE(SUM(CASE WHEN kind = 'waiver' THEN amount_cents ELSE 0 END), 0)"
        "   AS waived"
        " FROM campus_credit_entries WHERE account_id = ?",
        (account["id"],),
    )
    waivable = int(sums["spent"]) - int(sums["waived"]) if sums else 0
    if amount > waivable:
        raise ConflictError(
            f"account {code} has {waivable} cents of unwaived spending;"
            f" waiving {amount} would create credit from nothing"
        )
    return _move_money(db, actor, code, "waiver", amount, on, "", cleaned_reason)


@mutation
def set_account_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Freeze, reactivate or close an account; closing needs zero."""
    account = get_account(db, code)
    target = v.require_choice(status, ACCOUNT_STATUSES, "status")
    if target == "closed" and int(account["balance_cents"]) != 0:
        raise ConflictError(
            f"account {code} still holds {account['balance_cents']} cents;"
            " spend or refund it to zero before closing"
        )
    move_status(
        db,
        actor,
        "campus_credit_accounts",
        "campus_credit_account",
        "credit account",
        account,
        target,
        _ACCOUNT_TRANSITIONS,
    )
    return get_account(db, code)
