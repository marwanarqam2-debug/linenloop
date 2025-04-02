"""Defence contracts: priced pieces, turnaround, urgency, minimum.

A contract prices pieces for one unit -- wash price and replacement
value per item, a turnaround promise in hours, an urgency surcharge
in basis points applied per late day on deployment returns, and a
minimum charge the period statement enforces. Kits, uniform
programmes and deployments snapshot these prices, so re-pricing a
contract line never rewrites history already issued.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.defence_common import (
    CONTRACT_KINDS,
    audit,
    create_row,
    fetch_coded,
    insert_child_row,
    item_row,
    parse_day,
    refuse_duplicate_line,
    require_bps,
    require_cents,
    require_pieces,
    require_span,
    stamp,
)
from linenloop.defence_units import require_active_unit
from linenloop.errors import StateError
from linenloop.records import check_transition, record_status_change

_CONTRACT_SELECT = (
    "SELECT x.*, u.code AS unit_code, u.kind AS unit_kind,"
    " cu.code AS customer_code FROM defence_contracts x"
    " JOIN defence_units u ON u.id = x.unit_id"
    " JOIN customers cu ON cu.id = u.customer_id"
)
CONTRACT_STATUSES = ("draft", "active", "suspended", "expired", "terminated")
_CONTRACT_TRANSITIONS = {
    "draft": ("active", "terminated"),
    "active": ("suspended", "expired", "terminated"),
    "suspended": ("active", "expired", "terminated"),
    "expired": (),
    "terminated": (),
}


@mutation
def add_contract(
    db: Database,
    actor: str,
    code: str,
    unit_code: str,
    kind: str,
    starts_on: str,
    ends_on: str = "",
    turnaround_hours: int = 48,
    urgency_bps: int = 0,
    min_charge_cents: int = 0,
) -> Row:
    """Draft a contract for an active unit; priced lines come next."""
    code = v.require_code(code, "contract code")
    unit = require_active_unit(db, unit_code)
    start = parse_day(starts_on, "contract start")
    end = parse_day(ends_on, "contract end") if ends_on else None
    if end is not None and end < start:
        raise StateError("contract end must not be before its start")
    create_row(
        db,
        actor,
        "defence_contracts",
        "defence_contract",
        "contract",
        {
            "code": code,
            "unit_id": unit["id"],
            "kind": v.require_choice(kind, CONTRACT_KINDS, "contract kind"),
            "starts_on": start.isoformat(),
            "ends_on": end.isoformat() if end else None,
            "turnaround_hours": v.require_strict_int(turnaround_hours, "turnaround hours", 1, 720),
            "urgency_bps": require_bps(urgency_bps, "urgency basis points", 20_000),
            "min_charge_cents": require_cents(min_charge_cents, "minimum charge"),
            "status": "draft",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "unit": unit_code},
    )
    return get_contract(db, code)


def get_contract(db: Database, code: str) -> Row:
    contract = fetch_coded(db, _CONTRACT_SELECT, code, "contract")
    contract["lines"] = db.query(
        "SELECT l.*, i.code AS item_code FROM defence_contract_lines l"
        " JOIN items i ON i.id = l.item_id WHERE l.contract_id = ?"
        " ORDER BY i.code",
        (contract["id"],),
    )
    return contract


def fetch_contract(db: Database, code: str) -> Row:
    """The contract header alone, for cross-entity guards."""
    return fetch_coded(db, _CONTRACT_SELECT, code, "contract")


@mutation
def add_contract_line(
    db: Database,
    actor: str,
    contract_code: str,
    item_code: str,
    unit_price_cents: int,
    replacement_cents: int,
    par_pieces: int = 0,
) -> Row:
    """Price one item on a contract; closed contracts refuse lines."""
    contract = fetch_contract(db, contract_code)
    if contract["status"] in ("expired", "terminated"):
        raise StateError(f"contract {contract_code} is {contract['status']}; lines are frozen")
    item = item_row(db, item_code)
    refuse_duplicate_line(
        db, "defence_contract_lines", "contract_id", int(contract["id"]), int(item["id"])
    )
    insert_child_row(
        db,
        "defence_contract_lines",
        {
            "contract_id": contract["id"],
            "item_id": item["id"],
            "unit_price_cents": require_cents(unit_price_cents, "unit price"),
            "replacement_cents": require_cents(replacement_cents, "replacement value"),
            "par_pieces": require_pieces(par_pieces, "par pieces"),
        },
    )
    audit(
        db,
        actor,
        "defence_contract.line_add",
        "defence_contract",
        int(contract["id"]),
        {"code": contract_code, "item": item_code},
    )
    return get_contract(db, contract_code)


@mutation
def set_contract_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Move a contract through its lifecycle.

    Activation needs at least one priced line -- an active contract
    that prices nothing would let kits snapshot invented values --
    and a unit that is still active.
    """
    status = v.require_choice(status, CONTRACT_STATUSES, "status")
    contract = fetch_contract(db, code)
    check_transition(str(contract["status"]), status, _CONTRACT_TRANSITIONS, "contract", code)
    if status == "active":
        require_active_unit(db, str(contract["unit_code"]))
        lines = db.query_one(
            "SELECT COUNT(*) AS n FROM defence_contract_lines WHERE contract_id = ?",
            (contract["id"],),
        )
        if not lines or not int(lines["n"]):
            raise StateError(f"contract {code} prices no items; add a line before activating")
    record_status_change(db, actor, "defence_contracts", "defence_contract", code, contract, status)
    return get_contract(db, code)


def contract_statement(
    db: Database, contract_code: str, period_start: str, period_end: str
) -> dict[str, object]:
    """Exact period charges for one contract, minimum enforced.

    Deployment charges land on the day the deployment closed, decon
    costs on completion, uniform charges on return -- the day the
    liability crystallised, not the day pieces went out. The
    minimum charge only bites in a period with some activity; a
    silent period bills nothing rather than a standing fee nobody
    agreed to.
    """
    contract = fetch_contract(db, contract_code)
    start, end = require_span(period_start, period_end, "period")

    def total(sql: str) -> int:
        row = db.query_one(sql, (contract["id"], start.isoformat(), end.isoformat()))
        return int(row["total"]) if row and row["total"] is not None else 0

    deployment_cents = total(
        "SELECT COALESCE(SUM(charges_cents),0) AS total FROM defence_deployments"
        " WHERE contract_id = ? AND status = 'closed'"
        " AND closed_on BETWEEN ? AND ?"
    )
    decon_cents = total(
        "SELECT COALESCE(SUM(b.total_cost_cents),0) AS total"
        " FROM defence_decon_batches b"
        " JOIN defence_issues i ON i.id = b.issue_id"
        " JOIN defence_uniform_programmes p ON p.id = i.programme_id"
        " WHERE p.contract_id = ? AND b.completed_on BETWEEN ? AND ?"
    )
    uniform_cents = total(
        "SELECT COALESCE(SUM(i.charges_cents),0) AS total FROM defence_issues i"
        " JOIN defence_uniform_programmes p ON p.id = i.programme_id"
        " WHERE p.contract_id = ? AND i.returned_on BETWEEN ? AND ?"
    )
    subtotal = deployment_cents + decon_cents + uniform_cents
    minimum = int(contract["min_charge_cents"])
    billed = max(subtotal, minimum) if subtotal > 0 else 0
    return {
        "contract_code": contract_code,
        "unit_code": contract["unit_code"],
        "customer_code": contract["customer_code"],
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "deployment_cents": deployment_cents,
        "decon_cents": decon_cents,
        "uniform_cents": uniform_cents,
        "subtotal_cents": subtotal,
        "min_charge_cents": minimum,
        "minimum_shortfall_cents": billed - subtotal,
        "total_cents": billed,
    }
