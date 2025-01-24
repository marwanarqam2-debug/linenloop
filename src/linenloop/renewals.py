"""Contract renewals: proposed, priced, approved into successors.

A renewal never edits the expiring contract. It records the proposed
term and price movement, and approval creates the successor contract
with lines copied at the agreed change, so history stays readable.
"""

from __future__ import annotations

from datetime import date, timedelta

from linenloop import validation as v
from linenloop.arithmetic import reprice_cents
from linenloop.contracts import add_contract, get_contract
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.records import check_transition, ensure_new_code, fetch_by_code, optional_where

RENEWAL_STATUSES = ("proposed", "approved", "rejected", "withdrawn")
_RENEWAL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "proposed": ("approved", "rejected", "withdrawn"),
    "approved": (),
    "rejected": (),
    "withdrawn": (),
}


@mutation
def propose_renewal(
    db: Database,
    actor: str,
    code: str,
    contract_code: str,
    new_contract_code: str,
    price_change_bps: int = 0,
    term_months: int = 12,
) -> Row:
    code = v.require_code(code, "renewal code")
    ensure_new_code(db, "contract_renewals", code, "renewal code")
    contract = get_contract(db, contract_code)
    if contract["status"] == "ended":
        raise StateError(f"contract {contract_code} has ended; draft a fresh contract instead")
    v.require_code(new_contract_code, "new contract code")
    v.require_int(price_change_bps, "price change basis points", -5000, 5000)
    v.require_int(term_months, "term months", 1, 120)
    if contract["ends_on"]:
        starts = date.fromisoformat(str(contract["ends_on"])) + timedelta(days=1)
    else:
        starts = date.today()
    month = starts.month - 1 + term_months
    ends = starts.replace(year=starts.year + month // 12, month=month % 12 + 1) - timedelta(days=1)
    cursor = db.execute(
        "INSERT INTO contract_renewals (code, contract_id, proposed_starts_on,"
        " proposed_ends_on, price_change_bps, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (code, contract["id"], starts.isoformat(), ends.isoformat(), price_change_bps, utc_now()),
    )
    db.audit(
        actor,
        "contract.renewal_propose",
        "contract_renewal",
        cursor.lastrowid,
        {"contract": contract_code, "new_contract": new_contract_code},
    )
    # The successor code travels in the audit detail until approval creates it.
    return {**get_renewal(db, code), "new_contract_code": new_contract_code}


def get_renewal(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        "SELECT r.*, c.code AS contract_code, n.code AS successor_code"
        " FROM contract_renewals r JOIN contracts c ON c.id = r.contract_id"
        " LEFT JOIN contracts n ON n.id = r.new_contract_id WHERE r.code = ?",
        code,
        "contract renewal",
        "renewal code",
    )


def list_renewals(db: Database, status: str | None = None) -> list[Row]:
    if status is not None:
        status = v.require_choice(status, RENEWAL_STATUSES, "status")
    where, params = optional_where(("r.status", status))
    return db.query(
        "SELECT r.*, c.code AS contract_code FROM contract_renewals r"  # noqa: S608
        f" JOIN contracts c ON c.id = r.contract_id{where} ORDER BY r.proposed_starts_on",
        params,
    )


@mutation
def decide_renewal(
    db: Database, actor: str, code: str, decision: str, new_contract_code: str | None = None
) -> Row:
    renewal = get_renewal(db, code)
    decision = v.require_choice(decision, ("approved", "rejected", "withdrawn"), "decision")
    check_transition(str(renewal["status"]), decision, _RENEWAL_TRANSITIONS, "renewal", code)
    successor_id = None
    if decision == "approved":
        if not new_contract_code:
            raise ConflictError("approving a renewal needs the successor contract code")
        original = get_contract(db, str(renewal["contract_code"]))
        successor = add_contract(
            db,
            actor,
            new_contract_code,
            str(original["customer_code"]),
            str(renewal["proposed_starts_on"]),
            ends_on=str(renewal["proposed_ends_on"]),
            delivery_weekdays=str(original["delivery_weekdays"]),
            minimum_charge_cents=reprice_cents(
                int(original["minimum_charge_cents"]), int(renewal["price_change_bps"])
            ),
            site_code=original["site_code"],
            plant_code=original["plant_code"],
        )
        successor_id = int(successor["id"])
        for line in db.query(
            "SELECT item_id, par_level, rental_cents FROM contract_lines WHERE contract_id = ?",
            (original["id"],),
        ):
            rental = line["rental_cents"]
            db.execute(
                "INSERT INTO contract_lines (contract_id, item_id, par_level, rental_cents)"
                " VALUES (?, ?, ?, ?)",
                (
                    successor_id,
                    line["item_id"],
                    line["par_level"],
                    reprice_cents(int(rental), int(renewal["price_change_bps"]))
                    if rental is not None
                    else None,
                ),
            )
    db.execute(
        "UPDATE contract_renewals SET status = ?, decided_by = ?, new_contract_id = ? WHERE id = ?",
        (decision, actor, successor_id, renewal["id"]),
    )
    db.audit(
        actor,
        "contract.renewal_decide",
        "contract_renewal",
        int(renewal["id"]),
        {"decision": decision},
    )
    return get_renewal(db, code)


def expiring_contracts(db: Database, within_days: int = 90) -> list[Row]:
    v.require_int(within_days, "within days", 0, 3650)
    horizon = (date.today() + timedelta(days=within_days)).isoformat()
    return db.query(
        "SELECT c.code, cu.code AS customer_code, c.ends_on, c.status,"
        " (SELECT COUNT(*) FROM contract_renewals r WHERE r.contract_id = c.id"
        "  AND r.status = 'proposed') AS proposed_renewals"
        " FROM contracts c JOIN customers cu ON cu.id = c.customer_id"
        " WHERE c.ends_on IS NOT NULL AND c.ends_on <= ? AND c.status != 'ended'"
        " ORDER BY c.ends_on",
        (horizon,),
    )
