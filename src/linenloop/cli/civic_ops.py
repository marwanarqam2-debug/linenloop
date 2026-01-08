"""Civic operations leaves: credits, disclosure, budgets, overview.

Shares the ``civic`` group registered in
:mod:`linenloop.cli.civic`. Exit 1 is the negative answer: a KPI
period that breaches its target, an overview with an overdue
disclosure pack or an undecided service credit.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import civic_budgets, civic_credits, civic_disclosure, civic_overview
from linenloop.cli import common as c

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
cr, di, bu, ov = civic_credits, civic_disclosure, civic_budgets, civic_overview


def register_ops(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "kpi-add": (
                "write a public KPI into a framework: target, floor, max credit",
                call(
                    cr.add_kpi,
                    "code",
                    "framework",
                    "name",
                    "metric_kind",
                    "target_bps",
                    "max_credit_bps",
                    actor=True,
                    kw={"floor_bps": "floor_bps"},
                ),
                c.spec(
                    "code! framework! name! metric-kind! target-bps:int!",
                    "max-credit-bps:int! floor-bps:int=0",
                ),
            ),
            "kpi-record": (
                "record a measured KPI period (exit 1 on breach)",
                call(
                    cr.record_period,
                    "code",
                    "kpi",
                    "period_start",
                    "period_end",
                    "numerator",
                    "denominator",
                    "period_charge_cents",
                    "recorded_on",
                    actor=True,
                    negative_key="breached",
                ),
                c.spec(
                    "code! kpi! @period numerator:int! denominator:int!",
                    "period-charge-cents:int! recorded-on!",
                ),
            ),
            "credit-list": (
                "measured KPI periods and service credits by KPI and status",
                call(cr.list_periods, "kpi", "status", "limit"),
                c.spec("kpi status @limit"),
            ),
            "credit-decide": (
                "credit or waive a recorded breach (second person)",
                call(cr.decide_credit, "code", "decision", "on", actor=True),
                c.spec("=code decision! on!"),
            ),
            "disclosure-add": (
                "log a freedom-of-information style disclosure request",
                call(
                    di.add_disclosure,
                    "code",
                    "authority",
                    "requester",
                    "subject",
                    "received_on",
                    "due_on",
                    actor=True,
                ),
                c.spec("code! authority! requester! subject! received-on! due-on!"),
            ),
            "disclosure-item-add": (
                "add document metadata: release, redact or withhold, pages",
                call(
                    di.add_disclosure_item,
                    "disclosure",
                    "document",
                    "title",
                    "classification",
                    "pages",
                    actor=True,
                    kw={"exemption": "exemption"},
                ),
                c.spec("disclosure! document! title! classification! pages:int! exemption"),
            ),
            "disclosure-show": (
                "one disclosure pack with items and page totals",
                call(di.get_disclosure, "code"),
                c.spec("=code"),
            ),
            "disclosure-list": (
                "disclosure packs by status and authority, due first",
                call(di.list_disclosures, "status", "authority", "limit"),
                c.spec("status authority @limit"),
            ),
            "disclosure-move": (
                "gather, review, release or refuse (decisions second-person)",
                call(
                    di.move_disclosure,
                    "code",
                    "kind",
                    actor=True,
                    kw={"on": "on", "ground": "ground"},
                ),
                c.spec("=code kind! on ground"),
            ),
            "budget-add": (
                "draft a budget year for one authority and period",
                call(
                    bu.add_budget_year,
                    "code",
                    "authority",
                    "label",
                    "starts_on",
                    "ends_on",
                    "budget_cents",
                    actor=True,
                ),
                c.spec("code! authority! label! starts-on! ends-on! budget-cents:int!"),
            ),
            "budget-allocate": (
                "apportion a budget across categories (shares sum to 10000 bps)",
                call(bu.allocate_budget, "code", "allocations", actor=True),
                c.spec("=code allocations!"),
            ),
            "budget-spend-add": (
                "record a commitment, actual or credit against a budget year",
                call(
                    bu.add_spend_entry,
                    "code",
                    "budget",
                    "category",
                    "kind",
                    "amount_cents",
                    "entry_on",
                    "reference",
                    actor=True,
                    kw={"framework_code": "framework"},
                ),
                c.spec(
                    "code! budget! category! kind! amount-cents:int! entry-on!",
                    "reference! framework",
                ),
            ),
            "budget-report": (
                "one budget year: allocations, category spend, entries",
                call(bu.budget_report, "code"),
                c.spec("=code"),
            ),
            "budget-status": (
                "activate or close a budget year",
                call(bu.set_budget_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "overview": (
                "civic readiness digest (exit 1 on overdue/undecided)",
                call(ov.civic_overview, "as_of", negative_unless_key="ready"),
                c.spec("as-of!"),
            ),
        },
    )
