"""Defence command group: units, contracts, kits, deployments.

Military laundry contracts and deployment kits, with uniform
programmes, decontamination, stockpiles, relief allocation and
readiness in :mod:`linenloop.cli.defence_ops`. Money enters as
decimal strings parsed to exact cents by ``call_handler``; dates
are ISO days. Exit 1 is the negative answer: a kit quote is never
negative, but readiness and overview leaves in the ops module are.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import defence_contracts, defence_deployments, defence_kits, defence_units
from linenloop.cli import common as c
from linenloop.cli import defence_ops
from linenloop.cli.common import call_handler

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

un, ct = defence_units, defence_contracts
kt, dp = defence_kits, defence_deployments


def register(groups: SubParsers) -> None:
    group = c.add_group(
        groups,
        "defence",
        "defence and emergency services: units, kits, uniforms, decon, relief",
    )
    c.register_table(
        group,
        {
            "unit-add": (
                "register a military, fire, police or ambulance unit",
                call_handler(
                    un.add_unit,
                    "code",
                    "customer",
                    "name",
                    "kind",
                    "personnel",
                    "location",
                    actor=True,
                ),
                c.spec(
                    "code! customer! name! kind! personnel:int=0",
                    "location:default=",
                ),
            ),
            "unit-show": (
                "one unit",
                call_handler(un.get_unit, "code"),
                c.spec("=code"),
            ),
            "unit-status": (
                "suspend, reactivate or disband a unit",
                call_handler(un.set_unit_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "contract-add": (
                "draft a laundry, uniform, decon or standby contract",
                call_handler(
                    ct.add_contract,
                    "code",
                    "unit",
                    "kind",
                    "starts_on",
                    "ends_on",
                    "turnaround_hours",
                    "urgency_bps",
                    "min_charge",
                    actor=True,
                    money=(("min_charge", "minimum charge"),),
                ),
                c.spec(
                    "code! unit! kind! starts-on! ends-on:default=",
                    "turnaround-hours:int=48 urgency-bps:int=0",
                    "min-charge:default=0",
                ),
            ),
            "contract-line-add": (
                "price one item on a contract (wash and replacement)",
                call_handler(
                    ct.add_contract_line,
                    "contract",
                    "item",
                    "unit_price",
                    "replacement",
                    "par",
                    actor=True,
                    money=(
                        ("unit_price", "unit price"),
                        ("replacement", "replacement value"),
                    ),
                ),
                c.spec("contract! item! unit-price! replacement! par:int=0"),
            ),
            "contract-status": (
                "activate, suspend, expire or terminate a contract",
                call_handler(ct.set_contract_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "contract-statement": (
                "exact period charges, minimum charge enforced",
                call_handler(ct.contract_statement, "code", "period_start", "period_end"),
                c.spec("=code period-start! period-end!"),
            ),
            "kit-add": (
                "define a deployment kit on a contract",
                call_handler(kt.add_kit, "code", "contract", "name", "spare_bps", actor=True),
                c.spec("code! contract! name! spare-bps:int=0"),
            ),
            "kit-line-add": (
                "add a per-person line to a kit",
                call_handler(kt.add_kit_line, "kit", "item", "qty_per_person", actor=True),
                c.spec("kit! item! qty-per-person:int!"),
            ),
            "kit-quote": (
                "exact kit requirement and value at a headcount",
                call_handler(kt.quote_kit, "code", "personnel"),
                c.spec("=code personnel:int!"),
            ),
            "deployment-add": (
                "plan a deployment, snapshotting its kit quote",
                call_handler(
                    dp.add_deployment,
                    "code",
                    "kit",
                    "personnel",
                    "starts_on",
                    "ends_on",
                    "damage_bps",
                    actor=True,
                ),
                c.spec(
                    "code! kit! personnel:int! starts-on! ends-on!",
                    "damage-bps:int=0",
                ),
            ),
            "deployment-show": (
                "one deployment with lines and outstanding pieces",
                call_handler(dp.get_deployment, "code"),
                c.spec("=code"),
            ),
            "deployment-status": (
                "deploy, cancel, or close a fully graded deployment",
                call_handler(dp.set_deployment_status, "code", "status", "on", actor=True),
                c.spec("=code status! on:default="),
            ),
        },
    )
    defence_ops.register_ops(group)
