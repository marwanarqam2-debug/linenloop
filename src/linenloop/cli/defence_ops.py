"""Defence operations leaves: uniforms, decon, relief, readiness.

Shares the ``defence`` group registered in
:mod:`linenloop.cli.defence`. Exit 1 is the negative answer: overdue
uniform issues, an allocation that leaves relief demands short, a
readiness snapshot below the ready threshold, an overview with
issues. Graded returns arrive as compact line specs so one leaf
records the whole tranche: ``ITEM=good:damaged:lost`` for
deployments, ``ITEM=good:contaminated:damaged:lost`` for uniform
issues, ``ITEM=qty`` for a deployment issue.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    defence_allocation,
    defence_decon,
    defence_deployments,
    defence_issues,
    defence_programmes,
    defence_readiness,
    defence_relief,
    defence_stockpiles,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result, call_handler
from linenloop.db import Database
from linenloop.errors import ValidationError

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

dp, pr, iss, dc = (defence_deployments, defence_programmes, defence_issues, defence_decon)
sp, rl, al, rd = (defence_stockpiles, defence_relief, defence_allocation, defence_readiness)


def _parse_spec(text: str, fields: int, shape: str) -> dict[str, tuple[int, ...]]:
    """Parse ``ITEM=a:b:c,...`` grading specs; duplicates refuse."""
    spec: dict[str, tuple[int, ...]] = {}
    for part in text.split(","):
        code, sep, rest = part.partition("=")
        code = code.strip()
        if not sep or not code:
            raise ValidationError(f"lines look like {shape}: {part!r}")
        if code in spec:
            raise ValidationError(f"lines name item {code} twice")
        values = rest.strip().split(":")
        if len(values) != fields:
            raise ValidationError(f"lines look like {shape}: {part!r}")
        try:
            spec[code] = tuple(int(value) for value in values)
        except ValueError:
            raise ValidationError(f"line quantities are whole numbers: {part!r}") from None
    if not spec:
        raise ValidationError("lines must name at least one item")
    return spec


def _deployment_issue(db: Database, a: Args) -> Result:
    quantities = {code: counts[0] for code, counts in _parse_spec(a.lines, 1, "ITEM=qty").items()}
    return dp.issue_deployment(db, c.actor_from(a), a.code, a.on, quantities), 0


def _deployment_return(db: Database, a: Args) -> Result:
    grading = {
        code: (counts[0], counts[1], counts[2])
        for code, counts in _parse_spec(a.lines, 3, "ITEM=good:damaged:lost").items()
    }
    return dp.return_deployment(db, c.actor_from(a), a.code, a.on, grading), 0


def _issue_return(db: Database, a: Args) -> Result:
    grading = {
        code: (counts[0], counts[1], counts[2], counts[3])
        for code, counts in _parse_spec(a.lines, 4, "ITEM=good:contaminated:damaged:lost").items()
    }
    return iss.return_issue(db, c.actor_from(a), a.code, a.on, grading), 0


def register_ops(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "deployment-issue": (
                "issue pieces against a planned deployment (ITEM=qty)",
                _deployment_issue,
                c.spec("=code on! lines!"),
            ),
            "deployment-return": (
                "grade a return tranche (ITEM=good:damaged:lost)",
                _deployment_return,
                c.spec("=code on! lines!"),
            ),
            "programme-add": (
                "open a fire/police/ambulance uniform programme",
                call_handler(
                    pr.add_programme,
                    "code",
                    "contract",
                    "name",
                    "wearers",
                    "sets_per_wearer",
                    "turnaround_days",
                    "decon_protocol",
                    "damage_bps",
                    actor=True,
                ),
                c.spec(
                    "code! contract! name! wearers:int!",
                    "sets-per-wearer:int=2 turnaround-days:int=3",
                    "decon-protocol:default=standard damage-bps:int=0",
                ),
            ),
            "programme-line-add": (
                "add a set component to a uniform programme",
                call_handler(pr.add_programme_line, "programme", "item", "qty_per_set", actor=True),
                c.spec("programme! item! qty-per-set:int!"),
            ),
            "programme-show": (
                "one programme with set size and outstanding pieces",
                call_handler(pr.get_programme, "code"),
                c.spec("=code"),
            ),
            "issue-add": (
                "issue uniform sets to one wearer",
                call_handler(
                    iss.add_issue, "code", "programme", "wearer", "issued_on", "sets", actor=True
                ),
                c.spec("code! programme! wearer! issued-on! sets:int=1"),
            ),
            "issue-return": (
                "grade a uniform return (ITEM=good:contaminated:damaged:lost)",
                _issue_return,
                c.spec("=code on! lines!"),
            ),
            "issue-overdue": (
                "open issues past turnaround (exit 1 if any)",
                call_handler(iss.overdue_issues, "as_of", "limit", negative_key="has_overdue"),
                c.spec("as-of! @limit"),
            ),
            "decon-add": (
                "queue contaminated pieces from an issue for decontamination",
                call_handler(
                    dc.add_decon_batch,
                    "code",
                    "issue",
                    "contaminant",
                    "protocol",
                    "pieces",
                    "cost_per_piece",
                    actor=True,
                    money=(("cost_per_piece", "cost per piece"),),
                ),
                c.spec(
                    "code! issue! contaminant! protocol! pieces:int!", "cost-per-piece:default=0"
                ),
            ),
            "decon-status": (
                "start processing or cancel a decon batch",
                call_handler(dc.set_decon_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "decon-complete": (
                "complete a batch (cleared/failed/disposed, segregated)",
                call_handler(
                    dc.complete_decon_batch,
                    "code",
                    "on",
                    "cleared",
                    "failed",
                    "disposed",
                    actor=True,
                ),
                c.spec("=code on! cleared:int! failed:int=0 disposed:int=0"),
            ),
            "stockpile-add": (
                "register a relief stockpile with hard capacity",
                call_handler(
                    sp.add_stockpile, "code", "name", "kind", "location", "capacity", actor=True
                ),
                c.spec("code! name! kind! location! capacity:int!"),
            ),
            "stockpile-line-set": (
                "set one item's target depth and unit cost",
                call_handler(
                    sp.set_stockpile_line,
                    "stockpile",
                    "item",
                    "target",
                    "unit_cost",
                    actor=True,
                    money=(("unit_cost", "unit cost"),),
                ),
                c.spec("stockpile! item! target:int! unit-cost:default=0"),
            ),
            "stockpile-show": (
                "one stockpile: on-hand, reserved, fill, value",
                call_handler(sp.get_stockpile, "code"),
                c.spec("=code"),
            ),
            "stockpile-movement": (
                "receipt, issue, return or write off stockpile pieces",
                call_handler(
                    sp.record_movement,
                    "stockpile",
                    "item",
                    "kind",
                    "quantity",
                    "on",
                    "reference",
                    actor=True,
                ),
                c.spec("stockpile! item! kind! quantity:int! on!", "reference:default="),
            ),
            "relief-add": (
                "declare a disaster-relief operation",
                call_handler(
                    rl.add_relief_op,
                    "code",
                    "name",
                    "kind",
                    "location",
                    "starts_on",
                    "beneficiaries",
                    "priority",
                    actor=True,
                ),
                c.spec(
                    "code! name! kind! location! starts-on!", "beneficiaries:int=0 priority:int=3"
                ),
            ),
            "relief-demand-add": (
                "state one item demand for a relief operation",
                call_handler(rl.add_relief_demand, "op", "item", "needed", actor=True),
                c.spec("op! item! needed:int!"),
            ),
            "relief-show": (
                "one relief operation with demands and shortfall",
                call_handler(rl.get_relief_op, "code"),
                c.spec("=code"),
            ),
            "relief-status": (
                "mobilise, activate, demobilise, close or cancel an operation",
                call_handler(rl.set_relief_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "allocation-run": (
                "split a stockpile item across relief demands (exit 1 if short)",
                call_handler(
                    al.run_allocation,
                    "code",
                    "stockpile",
                    "item",
                    "on",
                    actor=True,
                    negative_key="has_shortfall",
                ),
                c.spec("code! stockpile! item! on!"),
            ),
            "allocation-dispatch": (
                "dispatch a reserved allocation (segregated)",
                call_handler(al.dispatch_allocation, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "allocation-cancel": (
                "cancel a reserved allocation, releasing stock and demands",
                call_handler(al.cancel_allocation, "code", actor=True),
                c.spec("=code"),
            ),
            "readiness-generate": (
                "generate a readiness snapshot (exit 1 below ready)",
                call_handler(
                    rd.generate_readiness, "code", "as_of", actor=True, negative_key="has_issues"
                ),
                c.spec("code! as-of!"),
            ),
            "readiness-publish": (
                "publish a readiness snapshot (segregated)",
                call_handler(rd.publish_readiness, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "overview": (
                "morning board: overdue, decon, shortfalls (exit 1 on issues)",
                call_handler(rd.defence_overview, "as_of", negative_key="has_issues"),
                c.spec("as-of!"),
            ),
        },
    )
