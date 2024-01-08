"""Compliance rule derivation: findings from evidence, not opinion.

Each rule reads records -- delivery lines, a wash batch, the open
outbreak covering the ward -- and returns findings with expected
and observed values. The check module persists and scores them."""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.deliveries import list_delivery_lines
from linenloop.errors import ConflictError, NotFoundError
from linenloop.healthcare_common import open_outbreak_for
from linenloop.ward_protocols import list_protocol_requirements


class Finding:
    """One derived finding before it is persisted."""

    def __init__(
        self,
        rule: str,
        severity: str,
        expected: str,
        observed: str,
        detail: str,
        item_id: int | None = None,
    ) -> None:
        self.rule = rule
        self.severity = severity
        self.expected = expected
        self.observed = observed
        self.detail = detail
        self.item_id = item_id


def delivery_findings(db: Database, protocol: Row, delivery: Row) -> tuple[list[Finding], int, int]:
    findings: list[Finding] = []
    requirements = {
        str(row["item_code"]): row for row in list_protocol_requirements(db, str(protocol["code"]))
    }
    delivered: dict[str, int] = {}
    checked = 0
    noncompliant = 0
    for line in list_delivery_lines(db, str(delivery["code"])):
        if line["kind"] == "deliver":
            actual = line["quantity_actual"]
            quantity = int(actual) if actual is not None else int(line["quantity_planned"])
            delivered[str(line["item_code"])] = quantity
            checked += quantity
        damaged = int(line["quantity_damaged"])
        if damaged:
            item = db.query_one("SELECT id FROM items WHERE code = ?", (line["item_code"],))
            findings.append(
                Finding(
                    "damaged_items",
                    "major",
                    "0 damaged",
                    f"{damaged} damaged",
                    f"delivery {delivery['code']} recorded damaged {line['item_code']}",
                    int(item["id"]) if item else None,
                )
            )
            noncompliant += damaged
    for item_code, requirement in requirements.items():
        observed = delivered.get(item_code, 0)
        minimum = int(requirement["min_stock"])
        if observed < minimum:
            item = db.query_one("SELECT id FROM items WHERE code = ?", (item_code,))
            findings.append(
                Finding(
                    "quantity_shortfall",
                    "major",
                    f"at least {minimum}",
                    f"{observed} delivered",
                    f"{item_code} below protocol minimum stock",
                    int(item["id"]) if item else None,
                )
            )
            noncompliant += minimum - observed
        if requirement["sterile_item"] and requirement["wash_program"] != "thermal_disinfect":
            findings.append(
                Finding(
                    "sterile_program",
                    "critical",
                    "thermal_disinfect",
                    str(requirement["wash_program"]),
                    f"sterile item {item_code} does not wash on thermal disinfection",
                )
            )
    for item_code, quantity in delivered.items():
        if item_code not in requirements and quantity:
            item = db.query_one("SELECT id FROM items WHERE code = ?", (item_code,))
            findings.append(
                Finding(
                    "unapproved_item",
                    "minor",
                    "protocol items only",
                    f"{quantity} x {item_code}",
                    f"{item_code} is not on protocol {protocol['code']}",
                    int(item["id"]) if item else None,
                )
            )
            noncompliant += quantity
    return findings, checked, noncompliant


def batch_findings(protocol: Row, batch: Row) -> tuple[list[Finding], int]:
    findings: list[Finding] = []
    if batch["program"] != protocol["required_program"]:
        findings.append(
            Finding(
                "wash_program",
                "critical",
                str(protocol["required_program"]),
                str(batch["program"]),
                f"batch {batch['code']} ran {batch['program']},"
                f" protocol requires {protocol['required_program']}",
            )
        )
    if batch["status"] == "failed":
        findings.append(
            Finding(
                "batch_failed",
                "critical",
                "done",
                "failed",
                f"batch {batch['code']} failed inspection",
            )
        )
    return findings, int(batch["pieces"])


def resolve_outbreak_finding(
    db: Database, protocol: Row, outbreak_code: str | None
) -> tuple[Row | None, list[Finding]]:
    """Link a named outbreak, and flag standard protocols mid-outbreak."""
    findings: list[Finding] = []
    named = None
    if outbreak_code:
        named = db.query_one(
            "SELECT * FROM outbreaks WHERE code = ?",
            (v.require_code(outbreak_code, "outbreak code"),),
        )
        if named is None:
            raise NotFoundError(f"no such outbreak: {outbreak_code}")
        if int(named["customer_id"]) != int(protocol["customer_id"]) or (
            named["ward_type"] != protocol["ward_type"]
        ):
            raise ConflictError(
                f"outbreak {outbreak_code} does not cover protocol {protocol['code']}"
            )
        if named["enhanced_protocol_id"] != protocol["id"]:
            findings.append(
                Finding(
                    "enhanced_protocol_required",
                    "critical",
                    "the outbreak enhanced protocol",
                    str(protocol["code"]),
                    f"outbreak {outbreak_code} is governed by its enhanced protocol",
                )
            )
        return named, findings
    covering = open_outbreak_for(
        db,
        int(protocol["customer_id"]),
        int(protocol["site_id"]) if protocol["site_id"] else None,
        str(protocol["ward_type"]),
    )
    if covering and not protocol["enhanced"]:
        findings.append(
            Finding(
                "enhanced_protocol_required",
                "critical",
                "enhanced protocol",
                str(protocol["code"]),
                f"outbreak {covering['code']} covers this ward; standard linen"
                " protocol does not satisfy enhanced laundry",
            )
        )
    return covering, findings
