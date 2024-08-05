"""Chart of accounts, role mappings and cost centres.

Split from :mod:`linenloop.gl` at the natural seam: this module owns
the chart and the mapping from operational roles to accounts; the
journal itself lives in ``gl``. Names are re-exported from ``gl`` so
callers keep one import.
"""

from __future__ import annotations

from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError
from linenloop.plants import get_plant
from linenloop.records import create_coded, ensure_new_code, fetch_by_code, insert_coded
from linenloop.validation import (
    check_listing,
    require_choice,
    require_code,
    require_text,
)

ACCOUNT_KINDS = ("asset", "liability", "equity", "revenue", "expense")
NORMAL_BALANCES = ("debit", "credit")
ROLES = (
    "accounts_receivable",
    "revenue",
    "tax_payable",
    "cash",
    "sales_returns",
    "accounts_payable",
    "purchases",
    "input_tax",
    "deposits_held",
    "depreciation_expense",
    "accumulated_depreciation",
    "asset_disposal",
    "fixed_assets",
)
_DEFAULT_NORMAL = {
    "asset": "debit",
    "expense": "debit",
    "liability": "credit",
    "equity": "credit",
    "revenue": "credit",
}


@mutation
def add_account(
    db: Database,
    actor: str,
    code: str,
    name: str,
    kind: str,
    normal_balance: str | None = None,
) -> Row:
    code = require_code(code)
    kind = require_choice(kind, ACCOUNT_KINDS, "account kind")
    normal = require_choice(
        normal_balance or _DEFAULT_NORMAL[kind], NORMAL_BALANCES, "normal balance"
    )
    create_coded(
        db,
        actor,
        "gl_accounts",
        "gl_account",
        "account",
        {
            "code": code,
            "name": require_text(name, "name"),
            "kind": kind,
            "normal_balance": normal,
            "created_at": utc_now(),
        },
        {"code": code, "kind": kind},
        action="gl.account",
    )
    return get_account(db, code)


def get_account(db: Database, code: str) -> Row:
    return fetch_by_code(db, "SELECT * FROM gl_accounts WHERE code = ?", code, "account")


def list_accounts(
    db: Database, kind: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    check_listing(limit)
    rows = db.query("SELECT * FROM gl_accounts ORDER BY code LIMIT ?", (limit,))
    if kind is not None:
        rows = [row for row in rows if row["kind"] == kind]
    if status is not None:
        rows = [row for row in rows if row["status"] == status]
    return rows


@mutation
def retire_account(db: Database, actor: str, code: str) -> Row:
    account = get_account(db, code)
    if account["status"] == "retired":
        raise StateError(f"account {code} is already retired")
    mapped = db.query_one("SELECT role FROM gl_mappings WHERE account_code = ?", (code,))
    if mapped:
        raise StateError(f"account {code} is mapped to role {mapped['role']}; remap first")
    db.execute("UPDATE gl_accounts SET status = 'retired' WHERE id = ?", (account["id"],))
    db.audit(actor, "gl.account_retire", "gl_account", int(account["id"]), {"code": code})
    return get_account(db, code)


@mutation
def set_mapping(db: Database, actor: str, role: str, account_code: str) -> Row:
    role = require_choice(role, ROLES, "mapping role")
    account = get_account(db, account_code)
    if account["status"] != "active":
        raise StateError(f"account {account_code} is retired")
    db.execute(
        "INSERT INTO gl_mappings (role, account_code, created_at) VALUES (?, ?, ?)"
        " ON CONFLICT(role) DO UPDATE SET account_code = excluded.account_code",
        (role, account_code, utc_now()),
    )
    db.audit(
        actor,
        "gl.mapping",
        "gl_account",
        int(account["id"]),
        {"role": role, "account": account_code},
    )
    return {"role": role, "account_code": account_code}


def list_mappings(db: Database) -> list[Row]:
    rows = db.query("SELECT role, account_code FROM gl_mappings ORDER BY role")
    mapped = {str(row["role"]) for row in rows}
    rows.extend({"role": role, "account_code": ""} for role in ROLES if role not in mapped)
    return sorted(rows, key=lambda row: str(row["role"]))


def mapped_account(db: Database, role: str) -> str:
    row = db.query_one("SELECT account_code FROM gl_mappings WHERE role = ?", (role,))
    if row is None:
        raise StateError(f"no GL account mapped for role {role}; set the mapping first")
    return str(row["account_code"])


@mutation
def add_cost_centre(
    db: Database, actor: str, code: str, name: str, plant_code: str | None = None
) -> Row:
    code = require_code(code)
    ensure_new_code(db, "cost_centres", code, "cost centre")
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else None
    insert_coded(
        db,
        actor,
        "cost_centres",
        "cost_centre",
        {
            "code": code,
            "name": require_text(name, "name"),
            "plant_id": plant_id,
            "created_at": utc_now(),
        },
        {"code": code, "plant": plant_code or ""},
        action="gl.cost_centre",
    )
    return get_cost_centre(db, code)


def get_cost_centre(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        "SELECT cc.*, p.code AS plant_code FROM cost_centres cc"
        " LEFT JOIN plants p ON p.id = cc.plant_id WHERE cc.code = ?",
        code,
        "cost centre",
    )


def list_cost_centres(db: Database, plant_code: str | None = None) -> list[Row]:
    rows = db.query(
        "SELECT cc.*, p.code AS plant_code FROM cost_centres cc"
        " LEFT JOIN plants p ON p.id = cc.plant_id ORDER BY cc.code"
    )
    if plant_code is not None:
        rows = [row for row in rows if row["plant_code"] == plant_code]
    return rows


# --- journal entries --------------------------------------------------------
