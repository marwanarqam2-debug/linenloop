"""Construction operations leaves: hire, subcontractors, welfare, charges.

Shares the ``construction`` group registered in
:mod:`linenloop.cli.construction`. Exit 1 is the negative answer:
welfare units overdue for service and an overview that is not
ready. Settlement leaves carry segregation of duties in the domain;
the actor settling may not be the creator, inspector or checker.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    construction_hire,
    construction_offhire,
    construction_reports,
    construction_sub_settle,
    construction_subs,
    construction_welfare,
)
from linenloop.cli import common as c

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
hi, oh, su, ss, we, re_ = (
    construction_hire,
    construction_offhire,
    construction_subs,
    construction_sub_settle,
    construction_welfare,
    construction_reports,
)


def register_ops(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "hire-item-add": (
                "add a tool or plant hire item",
                call(
                    hi.add_hire_item,
                    "code",
                    "name",
                    "category",
                    "daily_rate_cents",
                    actor=True,
                    kw={
                        "deposit_cents": "deposit_cents",
                        "replacement_cents": "replacement_cents",
                        "plant_code": "plant",
                    },
                ),
                c.spec(
                    "code! name! category! daily-rate-cents:int!",
                    "deposit-cents:int=0 replacement-cents:int=0 plant",
                ),
            ),
            "hire-item-list": (
                "hire items by status or category",
                call(hi.list_hire_items, "status", "category", "limit"),
                c.spec("status category @limit"),
            ),
            "hire-contract-add": (
                "reserve a hire item to a site",
                call(
                    hi.add_hire_contract,
                    "code",
                    "site",
                    "hire_item",
                    "starts_on",
                    "due_on",
                    actor=True,
                ),
                c.spec("code! site! hire-item! starts-on! due-on!"),
            ),
            "hire-contract-show": (
                "one hire contract with its charges",
                call(hi.get_hire_contract, "code"),
                c.spec("=code"),
            ),
            "hire-inspect": (
                "checkout or off-hire inspection (damage/loss charges)",
                call(
                    oh.inspect_hire,
                    "code",
                    "contract",
                    "kind",
                    "condition",
                    "inspected_on",
                    "inspector",
                    actor=True,
                    kw={
                        "damage_cents": "damage_cents",
                        "loss_cents": "loss_cents",
                        "notes": "notes",
                    },
                ),
                c.spec(
                    "code! contract! kind! condition! inspected-on! inspector!",
                    "damage-cents:int=0 loss-cents:int=0 notes",
                ),
            ),
            "hire-settle": (
                "settle a returned hire against its deposit (segregated)",
                call(oh.settle_hire, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "hire-report": (
                "hire volume and charges for a period",
                call(oh.hire_report, "period_start", "period_end"),
                c.spec("@period"),
            ),
            "sub-add": (
                "register a laundry subcontractor",
                call(
                    su.add_subcontractor,
                    "code",
                    "name",
                    "capacity_pieces_per_day",
                    "rate_cents_per_piece",
                    actor=True,
                    kw={
                        "speciality": "speciality",
                        "retention_bps": "retention_bps",
                        "quality_threshold_bps": "quality_threshold_bps",
                    },
                ),
                c.spec(
                    "code! name! capacity-pieces-per-day:int!",
                    "rate-cents-per-piece:int! speciality:default=general",
                    "retention-bps:int=0 quality-threshold-bps:int=500",
                ),
            ),
            "sub-list": (
                "laundry subcontractors",
                call(su.list_subcontractors, "status", "limit"),
                c.spec("status @limit"),
            ),
            "batch-send": (
                "send a subcontracted laundry batch (capacity-checked)",
                call(
                    su.send_batch,
                    "code",
                    "subcontractor",
                    "site",
                    "pieces",
                    "sent_on",
                    "due_on",
                    actor=True,
                    kw={"soil_class": "soil_class"},
                ),
                c.spec(
                    "code! subcontractor! site! pieces:int! sent-on! due-on!",
                    "soil-class:default=standard",
                ),
            ),
            "batch-return": (
                "record a batch return with rejections",
                call(
                    su.return_batch,
                    "code",
                    "returned_on",
                    "returned_pieces",
                    actor=True,
                    kw={"rejected_pieces": "rejected_pieces"},
                ),
                c.spec("=code returned-on! returned-pieces:int! rejected-pieces:int=0"),
            ),
            "batch-check": (
                "sample a returned batch for quality defects",
                call(
                    ss.check_batch,
                    "code",
                    "batch",
                    "sample_pieces",
                    "defects",
                    "checked_on",
                    "checker",
                    actor=True,
                    kw={"notes": "notes"},
                ),
                c.spec(
                    "code! batch! sample-pieces:int! defects:int!",
                    "checked-on! checker! notes",
                ),
            ),
            "batch-settle": (
                "settle a checked batch: deduction, retention, net (segregated)",
                call(ss.settle_batch, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "batch-list": (
                "subcontracted batches by status or subcontractor",
                call(su.list_batches, "status", "subcontractor", "limit"),
                c.spec("status subcontractor @limit"),
            ),
            "welfare-unit-add": (
                "install a site welfare unit",
                call(
                    we.add_welfare_unit,
                    "code",
                    "site",
                    "kind",
                    "name",
                    "installed_on",
                    actor=True,
                    kw={
                        "capacity": "capacity",
                        "service_cadence_days": "service_cadence_days",
                        "towel_par": "towel_par",
                        "consumable_cents_per_service": "consumable_cents_per_service",
                        "service_cents": "service_cents",
                    },
                ),
                c.spec(
                    "code! site! kind! name! installed-on! capacity:int=0",
                    "service-cadence-days:int=7 towel-par:int=0",
                    "consumable-cents-per-service:int=0 service-cents:int=0",
                ),
            ),
            "welfare-service": (
                "service a welfare unit: towels and consumables",
                call(
                    we.service_welfare_unit,
                    "code",
                    "unit",
                    "serviced_on",
                    actor=True,
                    kw={"towels_exchanged": "towels_exchanged"},
                ),
                c.spec("code! unit! serviced-on! towels-exchanged:int=0"),
            ),
            "welfare-list": (
                "welfare units by status or site",
                call(we.list_welfare_units, "status", "site", "limit"),
                c.spec("status site @limit"),
            ),
            "welfare-overdue": (
                "welfare units overdue for service (exit 1 when any)",
                call(we.welfare_overdue, "as_of", "site", "limit", negative_rows=True),
                c.spec("as-of! site @limit"),
            ),
            "charge-add": (
                "draft a site charge for a period",
                call(
                    re_.add_site_charge,
                    "code",
                    "site",
                    "period_start",
                    "period_end",
                    "total_cents",
                    actor=True,
                    kw={"description": "description"},
                ),
                c.spec("code! site! @period total-cents:int! description"),
            ),
            "charge-allocate": (
                "apportion a site charge across crews by headcount (segregated)",
                call(re_.allocate_site_charge, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "overview": (
                "construction readiness digest (exit 1 when not ready)",
                call(re_.construction_overview, "as_of", negative_unless_key="ready"),
                c.spec("as-of!"),
            ),
        },
    )
