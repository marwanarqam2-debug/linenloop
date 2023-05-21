"""Sourcing command groups: purchplan and rebate (stock groups alongside)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import purchase_plans, sourcing_reports, supplier_rebates
from linenloop.cli import common as c
from linenloop.cli import sourcing_stock
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft, flag = c.required, c.integer, c.defaulted, c.flag
LIMIT = c.LIMIT_ARG


# --- purchplan --------------------------------------------------------------


def _plan_generate(db: Database, a: Args) -> Result:
    plan = purchase_plans.generate_plan(
        db,
        c.actor_from(a),
        a.code,
        a.as_of,
        plant_code=a.plant,
        horizon_days=a.horizon_days,
        window_days=a.window_days,
        service_level_percent=a.service_level,
        category=a.category,
        notes=a.notes or "",
    )
    # A plan with nothing to order is the negative answer: stock
    # already covers the horizon, which the operator should notice.
    return plan, 1 if int(plan["lines"]) == 0 else 0


def _plan_list(db: Database, a: Args) -> Result:
    return purchase_plans.list_plans(db, a.status, a.limit), 0


def _plan_lines(db: Database, a: Args) -> Result:
    return purchase_plans.plan_lines(db, a.code, a.status), 0


def _plan_adjust(db: Database, a: Args) -> Result:
    return purchase_plans.adjust_plan_line(db, c.actor_from(a), a.code, a.consumable, a.packs), 0


def _plan_add_line(db: Database, a: Args) -> Result:
    return purchase_plans.add_plan_line(
        db, c.actor_from(a), a.code, a.consumable, a.packs, need_by_on=a.need_by
    ), 0


def _plan_convert(db: Database, a: Args) -> Result:
    result = purchase_plans.convert_plan(
        db, c.actor_from(a), a.code, a.order_prefix, ordered_on=a.ordered_on
    )
    # Skipped (unsourced) lines make the conversion partial.
    return result, 1 if int(result["skipped_lines"]) else 0


def _plan_cancel(db: Database, a: Args) -> Result:
    return purchase_plans.cancel_plan(db, c.actor_from(a), a.code, a.reason or ""), 0


def _plan_overdue(db: Database, a: Args) -> Result:
    return c.negative(purchase_plans.overdue_plan_lines(db, a.as_of))


def _register_purchplan(groups: SubParsers) -> None:
    g = c.add_group(groups, "purchplan", "demand-driven purchasing plans")
    c.register_table(
        g,
        {
            "generate": (
                "generate a draft plan from consumption history"
                " (exit 1 when nothing needs ordering)",
                _plan_generate,
                (
                    req("--code"),
                    req("--as-of"),
                    "--plant",
                    "--category",
                    int_arg("--horizon-days", 30),
                    int_arg("--window-days", 90),
                    int_arg("--service-level", 95),
                    "--notes",
                ),
            ),
            "lines": (
                "plan lines with need-by and order-by dates",
                _plan_lines,
                ("code", "--status"),
            ),
            "adjust": (
                "set a draft line's packs (0 skips the line)",
                _plan_adjust,
                ("code", req("--consumable"), int_arg("--packs")),
            ),
            "add-line": (
                "add a manual line at the cheapest offer",
                _plan_add_line,
                ("code", req("--consumable"), int_arg("--packs"), "--need-by"),
            ),
            "convert": (
                "draft purchase orders from approved lines"
                " (exit 1 when unsourced lines are skipped)",
                _plan_convert,
                ("code", req("--order-prefix"), "--ordered-on"),
            ),
            "cancel": ("cancel a plan", _plan_cancel, ("code", "--reason")),
            "overdue": (
                "approved lines past their order-by date (exit 1 when any)",
                _plan_overdue,
                (req("--as-of"),),
            ),
        },
    )
    c.show_leaf(g, "purchase plan", purchase_plans.get_plan)
    c.code_leaf(g, "approve", "approve a plan (second person)", purchase_plans.approve_plan)
    c.list_leaf(g, "list purchase plans", _plan_list, "--status")


# --- rebate -----------------------------------------------------------------


def _contract_add(db: Database, a: Args) -> Result:
    return supplier_rebates.add_contract(
        db,
        c.actor_from(a),
        a.code,
        a.supplier,
        a.title,
        a.starts,
        a.ends,
        basis=a.basis,
        notes=a.notes or "",
    ), 0


def _contract_list(db: Database, a: Args) -> Result:
    return supplier_rebates.list_contracts(db, a.status, a.supplier, a.limit), 0


def _contract_tier(db: Database, a: Args) -> Result:
    return supplier_rebates.add_tier(db, c.actor_from(a), a.code, a.threshold_cents, a.rate_bps), 0


def _contract_tiers(db: Database, a: Args) -> Result:
    return supplier_rebates.contract_tiers(db, a.code), 0


def _contract_status(status: str) -> c.Handler:
    def handle(db: Database, a: Args) -> Result:
        return supplier_rebates.set_contract_status(db, c.actor_from(a), a.code, status), 0

    return handle


def _rebate_spend(db: Database, a: Args) -> Result:
    return supplier_rebates.contract_spend(db, a.code, a.period_start, a.period_end), 0


def _rebate_accrue(db: Database, a: Args) -> Result:
    result = supplier_rebates.accrue_rebate(
        db, c.actor_from(a), a.code, a.period_start, a.period_end
    )
    # Accruing nothing is the negative answer worth noticing.
    return result, 1 if int(result["accrued_cents"]) == 0 else 0


def _rebate_accruals(db: Database, a: Args) -> Result:
    return supplier_rebates.list_accruals(db, a.code), 0


def _claim_add(db: Database, a: Args) -> Result:
    return supplier_rebates.add_claim(
        db,
        c.actor_from(a),
        a.code,
        a.contract,
        a.period_start,
        a.period_end,
        a.amount_cents,
        notes=a.notes or "",
    ), 0


def _claim_list(db: Database, a: Args) -> Result:
    return supplier_rebates.list_claims(db, a.status, a.contract, a.limit), 0


def _claim_status(status: str) -> c.Handler:
    def handle(db: Database, a: Args) -> Result:
        return supplier_rebates.set_claim_status(
            db,
            c.actor_from(a),
            a.code,
            status,
            on=a.on,
            settlement_ref=a.settlement_ref or "",
        ), 0

    return handle


def _rebate_summary(db: Database, a: Args) -> Result:
    rows = supplier_rebates.rebate_summary(db, a.supplier)
    outstanding = sum(
        int(row["accrued_cents"]) - int(row["settled_cents"]) - int(row["open_claims_cents"])
        for row in rows
    )
    # Unclaimed accrued rebate is money left on the table.
    return rows, 1 if outstanding > 0 else 0


def _rebate_expiring(db: Database, a: Args) -> Result:
    return c.negative(supplier_rebates.expiring_contracts(db, a.as_of, a.within_days))


def _register_rebate(groups: SubParsers) -> None:
    g = c.add_group(groups, "rebate", "supplier contracts and volume rebates")
    c.register_table(
        g,
        {
            "add-contract": (
                "add a draft supplier contract",
                _contract_add,
                (
                    req("--code"),
                    req("--supplier"),
                    req("--title"),
                    req("--starts"),
                    req("--ends"),
                    dft("--basis", "invoices"),
                    "--notes",
                ),
            ),
            "contracts": (
                "list supplier contracts",
                _contract_list,
                ("--status", "--supplier", LIMIT),
            ),
            "add-tier": (
                "add a volume tier (threshold cents, rate bps)",
                _contract_tier,
                ("code", int_arg("--threshold-cents"), int_arg("--rate-bps")),
            ),
            "tiers": ("list a contract's tiers", _contract_tiers, ("code",)),
            "activate": (
                "activate a contract with tiers",
                _contract_status("active"),
                ("code",),
            ),
            "terminate": (
                "terminate a contract",
                _contract_status("terminated"),
                ("code",),
            ),
            "spend": (
                "period spend and rebate on the contract basis",
                _rebate_spend,
                ("code", *c.PERIOD_ARGS),
            ),
            "accrue": (
                "snapshot the period accrual (exit 1 when nothing accrued)",
                _rebate_accrue,
                ("code", *c.PERIOD_ARGS),
            ),
            "accruals": ("list a contract's accruals", _rebate_accruals, ("code",)),
            "add-claim": (
                "draft a claim against a period accrual",
                _claim_add,
                (
                    req("--code"),
                    req("--contract"),
                    int_arg("--amount-cents"),
                    "--notes",
                    *c.PERIOD_ARGS,
                ),
            ),
            "claims": (
                "list rebate claims",
                _claim_list,
                ("--status", "--contract", LIMIT),
            ),
            "submit-claim": (
                "submit a draft claim",
                _claim_status("submitted"),
                ("code", "--on", "--settlement-ref"),
            ),
            "settle-claim": (
                "settle a submitted claim with a reference",
                _claim_status("settled"),
                ("code", "--on", "--settlement-ref"),
            ),
            "reject-claim": (
                "reject a claim",
                _claim_status("rejected"),
                ("code", "--on", "--settlement-ref"),
            ),
            "summary": (
                "accrued/claimed/settled per contract (exit 1 when rebate is unclaimed)",
                _rebate_summary,
                ("--supplier",),
            ),
            "expiring": (
                "active contracts expiring soon (exit 1 when any)",
                _rebate_expiring,
                (req("--as-of"), int_arg("--within-days", 30)),
            ),
        },
    )
    c.show_leaf(g, "supplier contract", supplier_rebates.get_contract)


def _digest(db: Database, a: Args) -> Result:
    digest = sourcing_reports.sourcing_digest(db, a.as_of)
    actionable = (
        digest["rebates"]["unclaimed_cents"] > 0
        or digest["consignment"]["overdue_payable_cents"] > 0
        or digest["spares"]["unprofiled"] > 0
    )
    return digest, 1 if actionable else 0


def _concentration(db: Database, a: Args) -> Result:
    report = sourcing_reports.spend_concentration(db, a.period_start, a.period_end)
    return report, 1 if report["concentrated"] else 0


def _register_sourcing(groups: SubParsers) -> None:
    g = c.add_group(groups, "sourcing", "procurement digest and concentration reports")
    c.register_table(
        g,
        {
            "digest": (
                "one-page sourcing picture (exit 1 when action is due)",
                _digest,
                (req("--as-of"),),
            ),
            "concentration": (
                "supplier spend concentration (exit 1 when concentrated)",
                _concentration,
                c.PERIOD_ARGS,
            ),
            "conversion": (
                "purchasing-plan conversion by plan",
                lambda db, a: (sourcing_reports.plan_conversion(db), 0),
                (),
            ),
            "yield": (
                "rebate yield and claim rate by contract",
                lambda db, a: (sourcing_reports.rebate_yield(db), 0),
                (),
            ),
            "exposure": (
                "consignment held value and open payables",
                lambda db, a: (sourcing_reports.consignment_exposure(db, a.as_of), 0),
                (req("--as-of"),),
            ),
            "bands": (
                "active VMI agreements by band position",
                lambda db, a: (sourcing_reports.vmi_band_summary(db), 0),
                (),
            ),
            "coverage": (
                "spare-parts criticality coverage",
                lambda db, a: (sourcing_reports.spares_coverage(db), 0),
                (),
            ),
        },
    )


def register(groups: SubParsers) -> None:
    _register_purchplan(groups)
    _register_rebate(groups)
    _register_sourcing(groups)
    sourcing_stock.register(groups)
