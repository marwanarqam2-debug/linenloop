"""ESG command group: definitions, scopes, reports, evidence packs.

Boundary choices are explicit flags -- ``--plant`` takes a plant
code or ``ALL`` and ``--scopes`` a set like ``1,2,3`` -- because a
report whose coverage defaults silently cannot be assured. Exit 1
is the negative answer: an inventory or categorisation with
unfactored/uncategorised kinds, a pack that is incomplete or fails
verification, a report carrying gaps. Handlers come from the
shared factory in :mod:`linenloop.cli.esg_ops`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import esg_definitions, esg_evidence, esg_inventory, esg_reports, esg_scopes
from linenloop.cli import common as c
from linenloop.cli import esg_ops
from linenloop.cli.common import Args, Result
from linenloop.cli.esg_ops import handler
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg = c.required, c.integer
LIMIT, PERIOD = c.LIMIT_ARG, c.PERIOD_ARGS
df, sc, inv, rp, ev = (esg_definitions, esg_scopes, esg_inventory, esg_reports, esg_evidence)


def _pack_verify(db: Database, a: Args) -> Result:
    result = ev.verify_pack(db, a.code)
    return result, 0 if result["verified"] and result["manifest_intact"] else 1


def register(groups: SubParsers) -> None:
    group = c.add_group(
        groups,
        "esg",
        "ESG reporting: definitions, scopes, reports, evidence, statements, targets",
    )
    c.register_table(
        group,
        {
            "definition-add": (
                "define an ESG report (framework, boundary, plant or ALL, scopes)",
                handler(
                    df.add_definition,
                    "code name framework boundary plant scopes methodology",
                    actor=True,
                ),
                (
                    req("--code"),
                    req("--name"),
                    req("--framework"),
                    req("--boundary"),
                    req("--plant"),
                    req("--scopes"),
                    req("--methodology"),
                ),
            ),
            "definition-list": (
                "ESG report definitions",
                handler(df.list_definitions, "status limit"),
                ("--status", LIMIT),
            ),
            "definition-show": (
                "one ESG report definition",
                handler(df.get_definition, "code"),
                ("code",),
            ),
            "scope-map-add": (
                "categorise a utility kind into a scope from a date",
                handler(
                    sc.add_scope_mapping,
                    "kind scope category effective_from rationale",
                    actor=True,
                ),
                (
                    req("--kind"),
                    int_arg("--scope"),
                    req("--category"),
                    req("--effective-from"),
                    req("--rationale"),
                ),
            ),
            "scope-map-list": (
                "scope categorisation mappings",
                handler(sc.list_scope_mappings, "kind"),
                ("--kind",),
            ),
            "scope-categorise": (
                "per-kind scope/factor coverage for a period (exit 1 on gaps)",
                handler(
                    sc.categorisation_report,
                    "period_start period_end plant",
                    ok_key="complete",
                ),
                (*PERIOD, req("--plant")),
            ),
            "inventory-preview": (
                "preview the period inventory without storing a report",
                handler(
                    inv.preview_inventory,
                    "period_start period_end plant scopes",
                    ok_key="complete",
                ),
                (*PERIOD, req("--plant"), req("--scopes")),
            ),
            "report-generate": (
                "generate an ESG report for a definition and period",
                handler(
                    rp.generate_report,
                    "code definition period_start period_end",
                    actor=True,
                    ok_key="complete",
                ),
                (req("--code"), req("--definition"), *PERIOD),
            ),
            "report-list": (
                "generated ESG reports",
                handler(rp.list_reports, "definition status limit"),
                ("--definition", "--status", LIMIT),
            ),
            "report-show": (
                "one ESG report (exit 1 when incomplete)",
                handler(rp.get_report, "code", ok_key="complete"),
                ("code",),
            ),
            "report-lines": (
                "report lines with factor provenance",
                handler(rp.report_lines, "code"),
                ("code",),
            ),
            "report-finalise": (
                "finalise a draft report (evidence, disclosure, findings gates)",
                handler(rp.finalise_report, "code on", actor=True),
                ("code", req("--on")),
            ),
            "report-restate": (
                "restate a report as a new version with a reason",
                handler(
                    rp.restate_report,
                    "code new_code reason",
                    actor=True,
                    ok_key="complete",
                ),
                ("code", req("--new-code"), req("--reason")),
            ),
            "report-compare": (
                "compare two versions of one report",
                handler(rp.compare_reports, "code other"),
                ("code", req("--other")),
            ),
            "pack-create": (
                "build an evidence pack manifest for a report",
                handler(ev.create_pack, "code report", actor=True, ok_key="is_complete"),
                (req("--code"), req("--report")),
            ),
            "pack-list": (
                "evidence packs",
                handler(ev.list_packs, "report status limit"),
                ("--report", "--status", LIMIT),
            ),
            "pack-show": ("one evidence pack", handler(ev.get_pack, "code"), ("code",)),
            "pack-items": (
                "evidence pack manifest items",
                handler(ev.pack_items, "code"),
                ("code",),
            ),
            "pack-completeness": (
                "evidence pack completeness (exit 1 on gaps)",
                handler(ev.pack_completeness, "code", ok_key="complete"),
                ("code",),
            ),
            "pack-seal": (
                "seal an evidence pack (waiver required over gaps)",
                handler(ev.seal_pack, "code on waiver", actor=True),
                ("code", req("--on"), "--waiver"),
            ),
            "pack-verify": (
                "verify a pack against current records (exit 1 on drift)",
                _pack_verify,
                ("code",),
            ),
        },
    )
    c.code_leaf(group, "definition-retire", "retire a report definition", df.retire_definition)
    esg_ops.register_ops(group)
