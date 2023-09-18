"""Sourcing stock groups: consignment, vmi and spares."""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import consignment, consignment_payables, spares, vmi
from linenloop.cli import common as c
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


def _cons_list(db: Database, a: Args) -> Result:
    return consignment.list_agreements(db, a.status, a.supplier, a.limit), 0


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


def _cons_movements(db: Database, a: Args) -> Result:
    return consignment_payables.list_movements(db, a.code, a.limit), 0


def _cons_payables(db: Database, a: Args) -> Result:
    return consignment_payables.list_payables(db, a.status, a.supplier, a.limit), 0


def _cons_settle(db: Database, a: Args) -> Result:
    return consignment_payables.settle_payable(
        db, c.actor_from(a), a.code, a.on, a.settlement_ref
    ), 0


def _cons_overdue(db: Database, a: Args) -> Result:
    return c.negative(consignment_payables.overdue_payables(db, a.as_of))


def _cons_position(db: Database, a: Args) -> Result:
    return consignment_payables.consignment_position(db), 0


def _register_consignment(groups: SubParsers) -> None:
    g = c.add_group(groups, "consignment", "supplier-owned stock held on site")
    c.register_table(
        g,
        {
            "add": (
                "add a draft consignment agreement",
                _cons_add,
                (
                    req("--code"),
                    req("--supplier"),
                    req("--consumable"),
                    int_arg("--unit-price-millicents"),
                    req("--starts"),
                    "--plant",
                    "--sku",
                    int_arg("--max-quantity", 0),
                    "--ends",
                    "--notes",
                ),
            ),
            "activate": (
                "activate an agreement",
                c.status_handler(consignment.set_agreement_status, "active"),
                ("code",),
            ),
            "suspend": (
                "suspend an agreement",
                c.status_handler(consignment.set_agreement_status, "suspended"),
                ("code",),
            ),
            "close": (
                "close an agreement holding nothing with no open payables",
                c.status_handler(consignment.set_agreement_status, "closed"),
                ("code",),
            ),
            "receive": (
                "receive supplier-owned stock (no payable)",
                _cons_receive,
                ("code", int_arg("--quantity"), req("--on"), "--reference"),
            ),
            "consume": (
                "consume stock, opening a payable at the agreed price",
                _cons_consume,
                ("code", int_arg("--quantity"), req("--payable-code"), req("--on"), "--reference"),
            ),
            "return": (
                "return unused stock to the supplier",
                _cons_return,
                ("code", int_arg("--quantity"), req("--on"), "--reference"),
            ),
            "reconcile": (
                "align held stock to a count (exit 1 on variance)",
                _cons_reconcile,
                (
                    "code",
                    int_arg("--counted"),
                    req("--on"),
                    flag("--bill-shrinkage"),
                    "--payable-code",
                ),
            ),
            "movements": (
                "agreement movement ledger",
                _cons_movements,
                ("code", LIMIT),
            ),
            "payables": (
                "list consignment payables",
                _cons_payables,
                ("--status", "--supplier", LIMIT),
            ),
            "settle": (
                "settle an open payable",
                _cons_settle,
                ("code", req("--on"), req("--settlement-ref")),
            ),
            "overdue": (
                "open payables past due (exit 1 when any)",
                _cons_overdue,
                (req("--as-of"),),
            ),
            "position": (
                "held value and open payables per supplier",
                _cons_position,
                (),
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


def _vmi_list(db: Database, a: Args) -> Result:
    return vmi.list_agreements(db, a.status, a.supplier, a.limit), 0


def _vmi_record(db: Database, a: Args) -> Result:
    result = vmi.record_proposal(
        db, c.actor_from(a), a.code, a.agreement, a.packs, a.on, notes=a.notes or ""
    )
    # A proposal that overfills past max is the negative answer.
    return result, 1 if result["exceeds_max"] else 0


def _vmi_generate(db: Database, a: Args) -> Result:
    rows = vmi.generate_proposals(db, c.actor_from(a), a.code_prefix, a.as_of)
    return rows, 1 if rows else 0


def _vmi_proposals(db: Database, a: Args) -> Result:
    return vmi.list_proposals(db, a.status, a.agreement, a.limit), 0


def _vmi_decide(accept: bool) -> c.Handler:
    def handle(db: Database, a: Args) -> Result:
        return vmi.decide_proposal(db, c.actor_from(a), a.code, accept), 0

    return handle


def _vmi_convert(db: Database, a: Args) -> Result:
    return vmi.convert_proposal(
        db, c.actor_from(a), a.code, a.order_code, ordered_on=a.ordered_on
    ), 0


def _vmi_compliance(db: Database, a: Args) -> Result:
    rows = vmi.compliance_report(db, a.supplier)
    return rows, 1 if any(row["band"] != "in_band" for row in rows) else 0


def _register_vmi(groups: SubParsers) -> None:
    g = c.add_group(groups, "vmi", "vendor-managed inventory bands and proposals")
    c.register_table(
        g,
        {
            "add": (
                "add a draft VMI agreement with a min/max band",
                _vmi_add,
                (
                    req("--code"),
                    req("--supplier"),
                    req("--consumable"),
                    req("--sku"),
                    int_arg("--min-quantity"),
                    int_arg("--max-quantity"),
                    req("--starts"),
                    "--plant",
                    int_arg("--review-days", 7),
                    "--notes",
                ),
            ),
            "activate": (
                "activate an agreement",
                c.status_handler(vmi.set_agreement_status, "active"),
                ("code",),
            ),
            "suspend": (
                "suspend an agreement",
                c.status_handler(vmi.set_agreement_status, "suspended"),
                ("code",),
            ),
            "close": (
                "close an agreement with no open proposals",
                c.status_handler(vmi.set_agreement_status, "closed"),
                ("code",),
            ),
            "record-proposal": (
                "record a supplier proposal (exit 1 when it exceeds max)",
                _vmi_record,
                (req("--code"), req("--agreement"), int_arg("--packs"), req("--on"), "--notes"),
            ),
            "generate": (
                "propose replenishment below min (exit 1 when proposals arise)",
                _vmi_generate,
                (req("--code-prefix"), req("--as-of")),
            ),
            "proposals": (
                "list replenishment proposals",
                _vmi_proposals,
                ("--status", "--agreement", LIMIT),
            ),
            "accept": ("accept a proposal", _vmi_decide(True), ("code",)),
            "reject": ("reject a proposal", _vmi_decide(False), ("code",)),
            "convert": (
                "draft a purchase order from an accepted proposal",
                _vmi_convert,
                ("code", req("--order-code"), "--ordered-on"),
            ),
            "compliance": (
                "band position and compliance score (exit 1 out of band)",
                _vmi_compliance,
                ("--supplier",),
            ),
        },
    )
    c.show_leaf(g, "vmi agreement", vmi.get_agreement)
    c.list_leaf(g, "list vmi agreements", _vmi_list, "--status", "--supplier")


# --- spares -----------------------------------------------------------------


def _spare_profile(db: Database, a: Args) -> Result:
    return spares.set_profile(
        db,
        c.actor_from(a),
        a.consumable,
        a.criticality,
        lead_time_days=a.lead_time_days,
        unit_cost_cents=a.unit_cost_cents,
        holding_rate_bps=a.holding_rate_bps,
        stockout_cost_cents=a.stockout_cost_cents,
        service_level_percent=a.service_level,
        review_days=a.review_days,
        notes=a.notes or "",
    ), 0


def _spare_list(db: Database, a: Args) -> Result:
    return spares.list_profiles(db, a.criticality), 0


def _spare_show(db: Database, a: Args) -> Result:
    return spares.get_profile(db, a.consumable), 0


def _spare_matrix(db: Database, a: Args) -> Result:
    return spares.criticality_matrix(db, a.as_of), 0


def _spare_recommend(db: Database, a: Args) -> Result:
    result = spares.recommend_min_max(db, a.consumable, a.as_of, a.window_days)
    return result, 1 if result["below_recommended_min"] else 0


def _spare_apply(db: Database, a: Args) -> Result:
    return spares.apply_min_max(db, c.actor_from(a), a.consumable, a.as_of, a.window_days), 0


def _spare_optimise(db: Database, a: Args) -> Result:
    rows = spares.optimisation_report(db, a.as_of, a.window_days)
    return rows, 1 if any(int(row["saving_cents_per_year"]) > 0 for row in rows) else 0


def _spare_unprofiled(db: Database, a: Args) -> Result:
    return c.negative(spares.unprofiled_spares(db))


def _spare_suggest_cost(db: Database, a: Args) -> Result:
    return spares.suggest_profile_cost(db, a.consumable), 0


def _register_spares(groups: SubParsers) -> None:
    g = c.add_group(groups, "spares", "spare-parts criticality and min/max optimisation")
    c.register_table(
        g,
        {
            "profile": (
                "set a spare's VED criticality and cost inputs",
                _spare_profile,
                (
                    req("--consumable"),
                    req("--criticality"),
                    int_arg("--lead-time-days", 7),
                    int_arg("--unit-cost-cents", 0),
                    int_arg("--holding-rate-bps", 2000),
                    int_arg("--stockout-cost-cents", 0),
                    (("--service-level",), {"type": int}),
                    (("--review-days",), {"type": int}),
                    "--notes",
                ),
            ),
            "show": ("show one spare profile", _spare_show, (req("--consumable"),)),
            "matrix": (
                "VED x ABC matrix with cell policies",
                _spare_matrix,
                ("--as-of",),
            ),
            "recommend": (
                "service-level min/max for one spare"
                " (exit 1 when stock is below the recommended min)",
                _spare_recommend,
                (req("--consumable"), "--as-of", int_arg("--window-days", 365)),
            ),
            "apply": (
                "write the recommended band to profile and consumable",
                _spare_apply,
                (req("--consumable"), "--as-of", int_arg("--window-days", 365)),
            ),
            "optimise": (
                "holding vs stockout cost, current vs recommended (exit 1 when a saving exists)",
                _spare_optimise,
                ("--as-of", int_arg("--window-days", 365)),
            ),
            "unprofiled": (
                "spare parts without a profile (exit 1 when any)",
                _spare_unprofiled,
                (),
            ),
            "suggest-cost": (
                "cheapest-offer unit cost for a new profile",
                _spare_suggest_cost,
                (req("--consumable"),),
            ),
        },
    )
    c.list_leaf(g, "list spare profiles", _spare_list, "--criticality")


def register(groups: SubParsers) -> None:
    _register_consignment(groups)
    _register_vmi(groups)
    _register_spares(groups)
