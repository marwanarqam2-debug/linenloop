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

from linenloop import sourcing_common as common
from linenloop import sourcing_math as maths
from linenloop import validation as v
from linenloop.consumables import get_consumable
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.plants import get_plant
from linenloop.purchase_orders import add_po_line, create_purchase_order
from linenloop.records import check_transition, ensure_new_code, fetch_by_code
from linenloop.suppliers import get_supplier_product, require_active_supplier

AGREEMENT_STATUSES = ("draft", "active", "suspended", "closed")
PROPOSAL_STATUSES = ("proposed", "accepted", "rejected", "converted")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "closed"),
    "active": ("suspended", "closed"),
    "suspended": ("active", "closed"),
    "closed": (),
}
_SELECT = (
    "SELECT va.*, s.code AS supplier_code, p.code AS plant_code,"
    " c.code AS consumable_code, c.unit"
    " FROM vmi_agreements va JOIN suppliers s ON s.id = va.supplier_id"
    " LEFT JOIN plants p ON p.id = va.plant_id"
    " JOIN consumables c ON c.id = va.consumable_id"
)
_PROPOSAL_SELECT = (
    "SELECT vp.*, va.code AS agreement_code, s.code AS supplier_code,"
    " c.code AS consumable_code, va.sku, po.code AS purchase_order_code,"
    " vp.packs * vp.unit_price_cents AS estimated_cost_cents"
    " FROM vmi_proposals vp JOIN vmi_agreements va ON va.id = vp.agreement_id"
    " JOIN suppliers s ON s.id = va.supplier_id"
    " JOIN consumables c ON c.id = va.consumable_id"
    " LEFT JOIN purchase_orders po ON po.id = vp.purchase_order_id"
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
    supplier = require_active_supplier(db, supplier_code)
    consumable = get_consumable(db, consumable_code)
    product = get_supplier_product(db, supplier_code, sku)
    if int(product["consumable_id"] or 0) != int(consumable["id"]):
        raise ConflictError(f"sku {sku} does not map to consumable {consumable_code}")
    v.require_int(min_quantity, "min quantity", 0, 1000000000)
    v.require_int(max_quantity, "max quantity", 1, 1000000000)
    if max_quantity <= min_quantity:
        raise ConflictError("max quantity must exceed min quantity")
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else None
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


def list_agreements(
    db: Database,
    status: str | None = None,
    supplier_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, AGREEMENT_STATUSES)
    return db.query(
        f"{_SELECT} WHERE (? IS NULL OR va.status = ?) AND (? IS NULL OR s.code = ?)"
        " ORDER BY va.code LIMIT ?",
        (status, status, supplier_code, supplier_code, limit),
    )


@mutation
def set_agreement_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, AGREEMENT_STATUSES, "status")
    agreement = get_agreement(db, code)
    check_transition(str(agreement["status"]), status, _TRANSITIONS, "vmi agreement", code)
    if status == "closed":
        open_proposals = db.query_one(
            "SELECT COUNT(*) AS n FROM vmi_proposals"
            " WHERE agreement_id = ? AND status IN ('proposed', 'accepted')",
            (agreement["id"],),
        )
        if open_proposals and int(open_proposals["n"]) > 0:
            raise ConflictError(f"agreement {code} has {open_proposals['n']} open proposal(s)")
    db.execute("UPDATE vmi_agreements SET status = ? WHERE id = ?", (status, agreement["id"]))
    db.audit(
        actor,
        "vmi.status",
        "vmi_agreement",
        int(agreement["id"]),
        {"code": code, "from": agreement["status"], "to": status},
    )
    return get_agreement(db, code)


def _position(db: Database, agreement: Row) -> tuple[int, int]:
    """(on hand, on order) for one agreement's consumable and plant."""
    plant_id = int(agreement["plant_id"]) if agreement["plant_id"] else None
    consumable_id = int(agreement["consumable_id"])
    on_hand = common.on_hand_by_consumable(db, plant_id).get(consumable_id, 0)
    on_order = common.on_order_by_consumable(db, plant_id).get(consumable_id, 0)
    return on_hand, on_order


def _insert_proposal(
    db: Database,
    actor: str,
    agreement: Row,
    code: str,
    packs: int,
    proposed_on: str,
    on_hand: int,
    notes: str,
) -> Row:
    product = get_supplier_product(db, str(agreement["supplier_code"]), str(agreement["sku"]))
    ensure_new_code(db, "vmi_proposals", v.require_code(code, "proposal code"), "vmi proposal")
    cursor = db.execute(
        "INSERT INTO vmi_proposals (code, agreement_id, proposed_on, on_hand, packs,"
        " pack_quantity, unit_price_cents, notes, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            agreement["id"],
            v.parse_date(proposed_on, "proposed date").isoformat(),
            on_hand,
            packs,
            product["pack_quantity"],
            product["unit_price_cents"],
            v.optional_text(notes, "notes"),
            utc_now(),
        ),
    )
    proposal_id = int(cursor.lastrowid or 0)
    db.audit(
        actor,
        "vmi.proposal",
        "vmi_proposal",
        proposal_id,
        {"code": code, "agreement": agreement["code"], "packs": packs},
    )
    return get_proposal(db, code)


@mutation
def record_proposal(
    db: Database,
    actor: str,
    code: str,
    agreement_code: str,
    packs: int,
    proposed_on: str,
    notes: str = "",
) -> Row:
    """Record a supplier-submitted replenishment proposal as submitted."""
    agreement = get_agreement(db, agreement_code)
    if agreement["status"] != "active":
        raise StateError(f"vmi agreement {agreement_code} is {agreement['status']}")
    v.require_int(packs, "packs", 1, 1000000)
    on_hand, on_order = _position(db, agreement)
    proposal = _insert_proposal(db, actor, agreement, code, packs, proposed_on, on_hand, notes)
    projected = on_hand + on_order + packs * int(proposal["pack_quantity"])
    return {
        **proposal,
        "projected_quantity": projected,
        "exceeds_max": projected > int(agreement["max_quantity"]),
    }


@mutation
def generate_proposals(db: Database, actor: str, code_prefix: str, as_of: str) -> list[Row]:
    """Propose replenishment to max wherever projected stock is below min.

    Agreements with an already-open proposal are skipped and named in
    that proposal's place by omission -- generating twice must not
    double-order. Returns the proposals created (possibly none).
    """
    prefix = v.require_code(code_prefix, "proposal code prefix")
    on = v.parse_date(as_of, "as-of date")
    agreements = list_agreements(db, "active", limit=10000)
    hand_map, order_map = common.stock_maps(db)
    created: list[Row] = []
    for agreement in agreements:
        plant_id = int(agreement["plant_id"]) if agreement["plant_id"] else None
        consumable_id = int(agreement["consumable_id"])
        on_hand = common.map_total(hand_map, consumable_id, plant_id)
        on_order = common.map_total(order_map, consumable_id, plant_id)
        projected = on_hand + on_order
        if projected >= int(agreement["min_quantity"]):
            continue
        open_row = db.query_one(
            "SELECT code FROM vmi_proposals WHERE agreement_id = ?"
            " AND status IN ('proposed', 'accepted')",
            (agreement["id"],),
        )
        if open_row:
            continue
        product = get_supplier_product(db, str(agreement["supplier_code"]), str(agreement["sku"]))
        pack = int(product["pack_quantity"])
        shortfall = int(agreement["max_quantity"]) - projected
        packs = max(-(-shortfall // pack), int(product["min_order_quantity"]))
        created.append(
            _insert_proposal(
                db,
                actor,
                agreement,
                f"{prefix}-{len(created) + 1}",
                packs,
                on.isoformat(),
                on_hand,
                f"projected {projected} below min {agreement['min_quantity']}",
            )
        )
    db.audit(actor, "vmi.generate", "vmi_proposal", None, {"proposals": len(created)})
    return created


def get_proposal(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        f"{_PROPOSAL_SELECT} WHERE vp.code = ?",
        code,
        "vmi proposal",
        "proposal code",
    )


def list_proposals(
    db: Database,
    status: str | None = None,
    agreement_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, PROPOSAL_STATUSES)
    return db.query(
        f"{_PROPOSAL_SELECT} WHERE (? IS NULL OR vp.status = ?)"
        " AND (? IS NULL OR va.code = ?) ORDER BY vp.id DESC LIMIT ?",
        (status, status, agreement_code, agreement_code, limit),
    )


@mutation
def decide_proposal(db: Database, actor: str, code: str, accept: bool) -> Row:
    proposal = get_proposal(db, code)
    if proposal["status"] != "proposed":
        raise StateError(f"proposal {code} is {proposal['status']}; it is already decided")
    status = "accepted" if accept else "rejected"
    db.execute(
        "UPDATE vmi_proposals SET status = ?, decided_by = ? WHERE id = ?",
        (status, actor, proposal["id"]),
    )
    db.audit(
        actor,
        "vmi.decide",
        "vmi_proposal",
        int(proposal["id"]),
        {"code": code, "to": status},
    )
    return get_proposal(db, code)


@mutation
def convert_proposal(
    db: Database,
    actor: str,
    code: str,
    order_code: str,
    ordered_on: str | None = None,
) -> Row:
    """Draft a purchase order from an accepted proposal."""
    proposal = get_proposal(db, code)
    if proposal["status"] != "accepted":
        raise StateError(
            f"proposal {code} is {proposal['status']}; only accepted proposals convert"
        )
    agreement = get_agreement(db, str(proposal["agreement_code"]))
    order = create_purchase_order(
        db,
        actor,
        v.require_code(order_code, "purchase order code"),
        str(proposal["supplier_code"]),
        plant_code=agreement["plant_code"],
        ordered_on=ordered_on,
        notes=f"vmi proposal {code}",
    )
    add_po_line(db, actor, order_code, str(proposal["sku"]), int(proposal["packs"]))
    db.execute(
        "UPDATE vmi_proposals SET status = 'converted', purchase_order_id = ? WHERE id = ?",
        (order["id"], proposal["id"]),
    )
    db.audit(
        actor,
        "vmi.convert",
        "vmi_proposal",
        int(proposal["id"]),
        {"code": code, "purchase_order": order_code},
    )
    return get_proposal(db, code)


def compliance_report(db: Database, supplier_code: str | None = None) -> list[Row]:
    """Band position and compliance score per active agreement."""
    agreements = list_agreements(db, "active", supplier_code, limit=10000)
    history = {
        int(row["agreement_id"]): row
        for row in db.query(
            "SELECT agreement_id,"
            " SUM(CASE WHEN status IN ('accepted', 'rejected', 'converted')"
            "   THEN 1 ELSE 0 END) AS decided,"
            " SUM(CASE WHEN status = 'rejected' THEN 1 ELSE 0 END) AS rejected,"
            " SUM(CASE WHEN status IN ('proposed', 'accepted') THEN 1 ELSE 0 END)"
            "   AS open_proposals"
            " FROM vmi_proposals GROUP BY agreement_id"
        )
    }
    hand_map, order_map = common.stock_maps(db)
    result: list[Row] = []
    for agreement in agreements:
        plant_id = int(agreement["plant_id"]) if agreement["plant_id"] else None
        consumable_id = int(agreement["consumable_id"])
        on_hand = common.map_total(hand_map, consumable_id, plant_id)
        on_order = common.map_total(order_map, consumable_id, plant_id)
        projected = on_hand + on_order
        minimum, maximum = int(agreement["min_quantity"]), int(agreement["max_quantity"])
        band = (
            "below_min"
            if projected < minimum
            else "above_max"
            if projected > maximum
            else "in_band"
        )
        stats = history.get(int(agreement["id"]), {})
        decided = int(stats.get("decided") or 0)
        rejected = int(stats.get("rejected") or 0)
        result.append(
            {
                "agreement_code": agreement["code"],
                "supplier_code": agreement["supplier_code"],
                "consumable_code": agreement["consumable_code"],
                "plant_code": agreement["plant_code"],
                "on_hand": on_hand,
                "on_order": on_order,
                "projected_quantity": projected,
                "min_quantity": minimum,
                "max_quantity": maximum,
                "band": band,
                "open_proposals": int(stats.get("open_proposals") or 0),
                "decided_proposals": decided,
                "rejected_proposals": rejected,
                "score_bps": maths.vmi_score(projected, minimum, maximum, decided, rejected),
            }
        )
    return sorted(result, key=lambda row: (int(row["score_bps"]), str(row["agreement_code"])))
