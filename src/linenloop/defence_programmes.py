"""Uniform programmes and per-wearer issue/return for fire and police.

A programme states how many wearers a station or division carries,
how many sets each wearer may hold at once, the turnaround promise
in days, and the decontamination protocol contaminated pieces must
meet. An issue snapshots the set composition at contract prices;
the wearer reference is attribution recorded by the operator (a
badge or locker number), not identity proof. Returns grade every
piece good, contaminated, damaged or lost: contaminated pieces are
accounted but not back in service -- they wait for a decon batch --
damaged pieces charge the programme's damage share of replacement,
and lost pieces charge replacement in full.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.defence_common import (
    PROTOCOLS,
    UNIFORM_UNIT_KINDS,
    audit,
    create_row,
    fetch_coded,
    insert_child_row,
    item_row,
    refuse_duplicate_line,
    require_bps,
    require_contract_line,
    require_pieces,
    stamp,
)
from linenloop.defence_contracts import fetch_contract
from linenloop.defence_units import require_active_unit
from linenloop.errors import StateError

_PROGRAMME_SELECT = (
    "SELECT x.*, u.code AS unit_code, u.kind AS unit_kind,"
    " c.code AS contract_code FROM defence_uniform_programmes x"
    " JOIN defence_units u ON u.id = x.unit_id"
    " JOIN defence_contracts c ON c.id = x.contract_id"
)


@mutation
def add_programme(
    db: Database,
    actor: str,
    code: str,
    contract_code: str,
    name: str,
    wearers: int,
    sets_per_wearer: int = 2,
    turnaround_days: int = 3,
    decon_protocol: str = "standard",
    damage_bps: int = 0,
) -> Row:
    """Open a uniform programme on a uniform/decon contract.

    Only fire, police and ambulance units wear issued sets; a
    military unit is kitted per deployment, so a programme for one
    is a category error, refused rather than recorded.
    """
    code = v.require_code(code, "programme code")
    contract = fetch_contract(db, contract_code)
    if contract["kind"] not in ("uniform", "decon"):
        raise StateError(
            f"contract {contract_code} is a {contract['kind']} contract;"
            " uniform programmes need a uniform or decon contract"
        )
    if contract["status"] in ("expired", "terminated"):
        raise StateError(f"contract {contract_code} is {contract['status']}")
    unit = require_active_unit(db, str(contract["unit_code"]))
    if unit["kind"] not in UNIFORM_UNIT_KINDS:
        raise StateError(
            f"unit {unit['code']} is {unit['kind']}; uniform programmes serve"
            f" {', '.join(UNIFORM_UNIT_KINDS)} units"
        )
    create_row(
        db,
        actor,
        "defence_uniform_programmes",
        "defence_uniform_programme",
        "uniform programme",
        {
            "code": code,
            "unit_id": unit["id"],
            "contract_id": contract["id"],
            "name": v.require_text(name, "name"),
            "wearers": require_pieces(wearers, "wearers", 1),
            "sets_per_wearer": v.require_strict_int(sets_per_wearer, "sets per wearer", 1, 20),
            "turnaround_days": v.require_strict_int(turnaround_days, "turnaround days", 1, 90),
            "decon_protocol": v.require_choice(decon_protocol, PROTOCOLS, "decon protocol"),
            "damage_bps": require_bps(damage_bps, "damage basis points"),
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "contract": contract_code},
    )
    return get_programme(db, code)


def get_programme(db: Database, code: str) -> Row:
    programme = fetch_coded(db, _PROGRAMME_SELECT, code, "uniform programme")
    programme["lines"] = db.query(
        "SELECT l.*, i.code AS item_code FROM defence_programme_lines l"
        " JOIN items i ON i.id = l.item_id WHERE l.programme_id = ?"
        " ORDER BY i.code",
        (programme["id"],),
    )
    per_set = sum(int(line["qty_per_set"]) for line in programme["lines"])
    programme["pieces_per_set"] = per_set
    programme["total_sets"] = int(programme["wearers"]) * int(programme["sets_per_wearer"])
    programme["total_pieces"] = programme["total_sets"] * per_set
    open_row = db.query_one(
        "SELECT COUNT(*) AS issues, COALESCE(SUM(pieces - accounted_pieces),0)"
        " AS outstanding FROM defence_issues"
        " WHERE programme_id = ? AND status = 'issued'",
        (programme["id"],),
    )
    programme["open_issues"] = int(open_row["issues"]) if open_row else 0
    programme["outstanding_pieces"] = int(open_row["outstanding"]) if open_row else 0
    return programme


def fetch_programme(db: Database, code: str) -> Row:
    return fetch_coded(db, _PROGRAMME_SELECT, code, "uniform programme")


@mutation
def add_programme_line(
    db: Database, actor: str, programme_code: str, item_code: str, qty_per_set: int
) -> Row:
    """Add a set component; the item must be priced on the contract."""
    programme = fetch_programme(db, programme_code)
    item = item_row(db, item_code)
    contract = fetch_contract(db, str(programme["contract_code"]))
    require_contract_line(db, contract, item)
    refuse_duplicate_line(
        db, "defence_programme_lines", "programme_id", int(programme["id"]), int(item["id"])
    )
    insert_child_row(
        db,
        "defence_programme_lines",
        {
            "programme_id": programme["id"],
            "item_id": item["id"],
            "qty_per_set": require_pieces(qty_per_set, "quantity per set", 1),
        },
    )
    audit(
        db,
        actor,
        "defence_uniform_programme.line_add",
        "defence_uniform_programme",
        int(programme["id"]),
        {"code": programme_code, "item": item_code},
    )
    return get_programme(db, programme_code)
