"""Sourcing stock groups: consignment, vmi and spares."""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import consignment, consignment_payables, vmi, vmi_proposals
from linenloop.cli import common as c
from linenloop.cli import sourcing_spares
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft, flag = c.required, c.integer, c.defaulted, c.flag
LIMIT = c.LIMIT_ARG


# --- consignment ------------------------------------------------------------


def _cons_add(db: Database, a: Args) -> Result:
    return consignment.add_agreement(
        db,
        c.actor_from(a),
        a.code,
        a.supplier,
        a.consumable,
        a.unit_price_millicents,
        a.starts,
        plant_code=a.plant,
        sku=a.sku or "",
        max_quantity=a.max_quantity,
        ends_on=a.ends,
        notes=a.notes or "",
    ), 0


_cons_list = c.call_handler(consignment.list_agreements, "status", "supplier", "limit")


def _cons_receive(db: Database, a: Args) -> Result:
    return consignment.receive_consignment(
        db, c.actor_from(a), a.code, a.quantity, a.on, reference=a.reference or ""
    ), 0


def _cons_consume(db: Database, a: Args) -> Result:
    return consignment.consume_consignment(
        db,
        c.actor_from(a),
        a.code,
        a.quantity,
        a.payable_code,
        a.on,
        reference=a.reference or "",
    ), 0


def _cons_return(db: Database, a: Args) -> Result:
    return consignment.return_consignment(
        db, c.actor_from(a), a.code, a.quantity, a.on, reference=a.reference or ""
    ), 0


def _cons_reconcile(db: Database, a: Args) -> Result:
    result = consignment.reconcile_consignment(
        db,
        c.actor_from(a),
        a.code,
        a.counted,
        a.on,
        bill_shrinkage=a.bill_shrinkage,
        payable_code=a.payable_code,
    )
    return result, 1 if int(result["variance"]) != 0 else 0


_cons_movements = c.call_handler(consignment_payables.list_movements, "code", "limit")


_cons_payables = c.call_handler(consignment_payables.list_payables, "status", "supplier", "limit")


_cons_settle = c.call_handler(
    consignment_payables.settle_payable, "code", "on", "settlement_ref", actor=True
)


def _cons_overdue(db: Database, a: Args) -> Result:
    return c.negative(consignment_payables.overdue_payables(db, a.as_of))


_cons_position = c.call_handler(consignment_payables.consignment_position)


def _register_consignment(groups: SubParsers) -> None:
    g = c.add_group(groups, "consignment", "supplier-owned stock held on site")
    c.register_table(
        g,
        {
            "add": (
                "add a draft consignment agreement",
                _cons_add,
                c.spec(
                    "code! supplier! consumable! unit-price-millicents:int! starts!",
                    "plant sku max-quantity:int=0 ends notes",
                ),
            ),
            "activate": (
                "activate an agreement",
                c.status_handler(consignment.set_agreement_status, "active"),
                c.spec("=code"),
            ),
            "suspend": (
                "suspend an agreement",
                c.status_handler(consignment.set_agreement_status, "suspended"),
                c.spec("=code"),
            ),
            "close": (
                "close an agreement holding nothing with no open payables",
                c.status_handler(consignment.set_agreement_status, "closed"),
                c.spec("=code"),
            ),
            "receive": (
                "receive supplier-owned stock (no payable)",
                _cons_receive,
                c.spec("=code quantity:int! on! reference"),
            ),
            "consume": (
                "consume stock, opening a payable at the agreed price",
                _cons_consume,
                c.spec("=code quantity:int! payable-code! on! reference"),
            ),
            "return": (
                "return unused stock to the supplier",
                _cons_return,
                c.spec("=code quantity:int! on! reference"),
            ),
            "reconcile": (
                "align held stock to a count (exit 1 on variance)",
                _cons_reconcile,
                c.spec("=code counted:int! on! bill-shrinkage:flag payable-code"),
            ),
            "movements": (
                "agreement movement ledger",
                _cons_movements,
                c.spec("=code @limit"),
            ),
            "payables": (
                "list consignment payables",
                _cons_payables,
                c.spec("status supplier @limit"),
            ),
            "settle": (
                "settle an open payable",
                _cons_settle,
                c.spec("=code on! settlement-ref!"),
            ),
            "overdue": (
                "open payables past due (exit 1 when any)",
                _cons_overdue,
                c.spec("as-of!"),
            ),
            "position": (
                "held value and open payables per supplier",
                _cons_position,
                c.spec(),
            ),
        },
    )
    c.show_leaf(g, "consignment agreement", consignment.get_agreement)
    c.list_leaf(g, "list consignment agreements", _cons_list, "--status", "--supplier")


# --- vmi --------------------------------------------------------------------


def _vmi_add(db: Database, a: Args) -> Result:
    return vmi.add_agreement(
        db,
        c.actor_from(a),
        a.code,
        a.supplier,
        a.consumable,
        a.sku,
        a.min_quantity,
        a.max_quantity,
        a.starts,
        plant_code=a.plant,
        review_days=a.review_days,
        notes=a.notes or "",
    ), 0


_vmi_list = c.call_handler(vmi.list_agreements, "status", "supplier", "limit")


def _vmi_record(db: Database, a: Args) -> Result:
    result = vmi_proposals.record_proposal(
        db, c.actor_from(a), a.code, a.agreement, a.packs, a.on, notes=a.notes or ""
    )
    # A proposal that overfills past max is the negative answer.
    return result, 1 if result["exceeds_max"] else 0


def _vmi_generate(db: Database, a: Args) -> Result:
    rows = vmi_proposals.generate_proposals(db, c.actor_from(a), a.code_prefix, a.as_of)
    return rows, 1 if rows else 0


_vmi_proposals = c.call_handler(vmi_proposals.list_proposals, "status", "agreement", "limit")


def _vmi_decide(accept: bool) -> c.Handler:
    def handle(db: Database, a: Args) -> Result:
        return vmi_proposals.decide_proposal(db, c.actor_from(a), a.code, accept), 0

    return handle


_vmi_convert = c.call_handler(
    vmi_proposals.convert_proposal,
    "code",
    "order_code",
    actor=True,
    kw={"ordered_on": "ordered_on"},
)


def _vmi_compliance(db: Database, a: Args) -> Result:
    rows = vmi_proposals.compliance_report(db, a.supplier)
    return rows, 1 if any(row["band"] != "in_band" for row in rows) else 0


def _register_vmi(groups: SubParsers) -> None:
    g = c.add_group(groups, "vmi", "vendor-managed inventory bands and proposals")
    c.register_table(
        g,
        {
            "add": (
                "add a draft VMI agreement with a min/max band",
                _vmi_add,
                c.spec(
                    "code! supplier! consumable! sku! min-quantity:int!",
                    "max-quantity:int! starts! plant review-days:int=7 notes",
                ),
            ),
            "activate": (
                "activate an agreement",
                c.status_handler(vmi.set_agreement_status, "active"),
                c.spec("=code"),
            ),
            "suspend": (
                "suspend an agreement",
                c.status_handler(vmi.set_agreement_status, "suspended"),
                c.spec("=code"),
            ),
            "close": (
                "close an agreement with no open proposals",
                c.status_handler(vmi.set_agreement_status, "closed"),
                c.spec("=code"),
            ),
            "record-proposal": (
                "record a supplier proposal (exit 1 when it exceeds max)",
                _vmi_record,
                c.spec("code! agreement! packs:int! on! notes"),
            ),
            "generate": (
                "propose replenishment below min (exit 1 when proposals arise)",
                _vmi_generate,
                c.spec("code-prefix! as-of!"),
            ),
            "proposals": (
                "list replenishment proposals",
                _vmi_proposals,
                c.spec("status agreement @limit"),
            ),
            "accept": ("accept a proposal", _vmi_decide(True), c.spec("=code")),
            "reject": ("reject a proposal", _vmi_decide(False), c.spec("=code")),
            "convert": (
                "draft a purchase order from an accepted proposal",
                _vmi_convert,
                c.spec("=code order-code! ordered-on"),
            ),
            "compliance": (
                "band position and compliance score (exit 1 out of band)",
                _vmi_compliance,
                c.spec("supplier"),
            ),
        },
    )
    c.show_leaf(g, "vmi agreement", vmi.get_agreement)
    c.list_leaf(g, "list vmi agreements", _vmi_list, "--status", "--supplier")


# --- spares -----------------------------------------------------------------


def register(groups: SubParsers) -> None:
    sourcing_spares.register(groups)
    _register_consignment(groups)
    _register_vmi(groups)
