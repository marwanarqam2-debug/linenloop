"""Vendor-managed inventory: bands the supplier replenishes against.

A VMI agreement hands one consumable at one plant to one supplier
with a min/max band in base units. Proposals -- generated here when
projected stock (on hand plus on order) falls below min, or recorded
as the supplier submitted them -- are the auditable trail: each is
accepted or rejected by a named person, and an accepted proposal
converts to an ordinary draft purchase order. Compliance scoring
prices band position and rejection history so "the supplier manages
it" is a measured claim, not a hope. Stock above max is scored too:
overfill is the supplier's cash sitting on our shelf.
"""

from __future__ import annotations

from linenloop import sourcing_agreements as agreements
from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError
from linenloop.records import ensure_new_code, fetch_by_code

AGREEMENT_STATUSES = agreements.AGREEMENT_STATUSES
_SELECT = (
    "SELECT va.*, s.code AS supplier_code, p.code AS plant_code,"
    " c.code AS consumable_code, c.unit"
    " FROM vmi_agreements va JOIN suppliers s ON s.id = va.supplier_id"
    " LEFT JOIN plants p ON p.id = va.plant_id"
    " JOIN consumables c ON c.id = va.consumable_id"
)

_SPEC = agreements.AgreementSpec(
    table="vmi_agreements",
    alias="va",
    label="vmi agreement",
    audit_prefix="vmi",
    entity="vmi_agreement",
    select=_SELECT,
)


@mutation
def add_agreement(
    db: Database,
    actor: str,
    code: str,
    supplier_code: str,
    consumable_code: str,
    sku: str,
    min_quantity: int,
    max_quantity: int,
    starts_on: str,
    plant_code: str | None = None,
    review_days: int = 7,
    notes: str = "",
) -> Row:
    code = v.require_code(code, "vmi agreement code")
    supplier, consumable, plant_id = agreements.resolve_parties(
        db, supplier_code, consumable_code, plant_code, sku
    )
    v.require_int(min_quantity, "min quantity", 0, 1000000000)
    v.require_int(max_quantity, "max quantity", 1, 1000000000)
    if max_quantity <= min_quantity:
        raise ConflictError("max quantity must exceed min quantity")
    clash = db.query_one(
        "SELECT code FROM vmi_agreements WHERE consumable_id = ? AND plant_id IS ?"
        " AND status IN ('draft', 'active', 'suspended')",
        (consumable["id"], plant_id),
    )
    if clash:
        raise ConflictError(
            f"agreement {clash['code']} already manages {consumable_code} at this plant"
        )
    ensure_new_code(db, "vmi_agreements", code, "vmi agreement")
    cursor = db.execute(
        "INSERT INTO vmi_agreements (code, supplier_id, plant_id, consumable_id, sku,"
        " min_quantity, max_quantity, review_days, starts_on, created_by, notes,"
        " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            supplier["id"],
            plant_id,
            consumable["id"],
            sku,
            min_quantity,
            max_quantity,
            v.require_int(review_days, "review days", 1, 366),
            v.parse_date(starts_on, "start date").isoformat(),
            actor,
            v.optional_text(notes, "notes"),
            utc_now(),
        ),
    )
    agreement_id = int(cursor.lastrowid or 0)
    db.audit(actor, "vmi.add", "vmi_agreement", agreement_id, {"code": code})
    return get_agreement(db, code)


def get_agreement(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, f"{_SELECT} WHERE va.code = ?", code, "vmi agreement", "agreement code"
    )


list_agreements = agreements.agreement_lister(_SPEC)


@mutation
def set_agreement_status(db: Database, actor: str, code: str, status: str) -> Row:
    def close_guard(agreement: Row) -> None:
        open_proposals = db.query_one(
            "SELECT COUNT(*) AS n FROM vmi_proposals"
            " WHERE agreement_id = ? AND status IN ('proposed', 'accepted')",
            (agreement["id"],),
        )
        if open_proposals and int(open_proposals["n"]) > 0:
            raise ConflictError(f"agreement {code} has {open_proposals['n']} open proposal(s)")

    agreements.set_agreement_status(
        db, _SPEC, actor, code, status, get_agreement(db, code), close_guard
    )
    return get_agreement(db, code)
