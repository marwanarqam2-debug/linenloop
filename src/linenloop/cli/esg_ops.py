"""ESG operations leaves: statements, targets, assurance, disclosure.

Shares the ``esg`` group registered in :mod:`linenloop.cli.esg`.
Exit 1 is the negative answer: a statement run that does not
reconcile, a target off its path, overdue findings, an unsigned
disclosure checklist, an overview carrying gaps. Figures that
depend on a date take it explicitly (``--as-of``, ``--on``).
Handlers are built by one factory from the domain function and the
argument names it takes, so the leaf table reads as the catalogue.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from linenloop import esg_assurance, esg_disclosure, esg_overview, esg_statements, esg_targets
from linenloop.cli import common as c
from linenloop.cli.common import Args, Handler, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg = c.required, c.integer
LIMIT, PERIOD = c.LIMIT_ARG, c.PERIOD_ARGS
st, tg, au, di, ov = esg_statements, esg_targets, esg_assurance, esg_disclosure, esg_overview


def handler(
    fn: Callable[..., Any],
    attrs: str,
    *,
    actor: bool = False,
    ok_key: str = "",
    bad_key: str = "",
) -> Handler:
    """Handler calling ``fn(db, [actor,] *attrs)``; exit 1 on a negative key.

    ``ok_key`` names a result field that must be truthy for exit 0;
    ``bad_key`` names one whose truthiness means exit 1. Optional
    text arguments arrive as None and are passed as "".
    """
    names = attrs.split()

    def handle(db: Database, a: Args) -> Result:
        values = [
            getattr(a, name) or ""
            if name in ("guidance", "evidence_note", "waiver")
            else getattr(a, name)
            for name in names
        ]
        result = fn(db, c.actor_from(a), *values) if actor else fn(db, *values)
        if ok_key:
            return result, 0 if result[ok_key] else 1
        if bad_key:
            return result, 1 if result[bad_key] else 0
        return result, 0

    return handle


def _trend(db: Database, a: Args) -> Result:
    result = ov.monthly_trend(db, a.period_start, a.period_end, a.plant, a.scopes)
    gaps = any(m["unfactored_kinds"] or m["uncategorised_grams_milli"] for m in result["months"])
    return result, 1 if gaps else 0


def _progress(db: Database, a: Args) -> Result:
    result = tg.progress_report(db, a.code)
    return result, 1 if result["latest_on_track"] is False else 0


def register_ops(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "statement-run": (
                "allocate a report total to customers on a stated basis",
                handler(st.run_statements, "code report basis", actor=True),
                (req("--code"), req("--report"), req("--basis")),
            ),
            "statement-run-show": (
                "one statement run with its methodology",
                handler(st.get_run, "code"),
                ("code",),
            ),
            "statement-list": (
                "customer carbon statements",
                handler(st.list_statements, "run customer limit"),
                ("--run", "--customer", LIMIT),
            ),
            "statement-show": (
                "one customer statement",
                handler(st.get_statement, "code"),
                ("code",),
            ),
            "statement-reconcile": (
                "reconcile a statement run to its report (exit 1 if not)",
                handler(st.reconcile_run, "code", ok_key="reconciled"),
                ("code",),
            ),
            "target-add": (
                "add a science-based target (base computed or explicit)",
                handler(
                    tg.add_target,
                    "code name scopes base_year base_grams_milli base_source "
                    "target_year reduction_bps pathway plant",
                    actor=True,
                ),
                (
                    req("--code"),
                    req("--name"),
                    req("--scopes"),
                    int_arg("--base-year"),
                    ("--base-grams-milli", {"type": int}),
                    req("--base-source"),
                    int_arg("--target-year"),
                    int_arg("--reduction-bps"),
                    req("--pathway"),
                    req("--plant"),
                ),
            ),
            "target-list": (
                "science-based targets",
                handler(tg.list_targets, "status limit"),
                ("--status", LIMIT),
            ),
            "target-show": ("one science-based target", handler(tg.get_target, "code"), ("code",)),
            "target-path": (
                "target path values by year",
                handler(tg.target_path, "code"),
                ("code",),
            ),
            "target-progress-record": (
                "record a year's actual against a target",
                handler(
                    tg.record_progress,
                    "code year actual_grams_milli source plant",
                    actor=True,
                    ok_key="latest_on_track",
                ),
                (
                    "code",
                    int_arg("--year"),
                    ("--actual-grams-milli", {"type": int}),
                    req("--source"),
                    req("--plant"),
                ),
            ),
            "target-progress": (
                "progress against the target path (exit 1 off track)",
                _progress,
                ("code",),
            ),
            "target-required": (
                "required annual reduction, linear and compound",
                handler(tg.required_reduction, "code"),
                ("code",),
            ),
            "finding-add": (
                "raise an assurance finding against a report",
                handler(
                    au.add_finding,
                    "code report severity category title detail raised_on due_on",
                    actor=True,
                ),
                (
                    req("--code"),
                    req("--report"),
                    req("--severity"),
                    req("--category"),
                    req("--title"),
                    req("--detail"),
                    req("--raised-on"),
                    req("--due-on"),
                ),
            ),
            "finding-list": (
                "assurance findings",
                handler(au.list_findings, "report status severity limit"),
                ("--report", "--status", "--severity", LIMIT),
            ),
            "finding-show": (
                "one finding with management responses",
                handler(au.get_finding, "code"),
                ("code",),
            ),
            "finding-respond": (
                "record a management response and action plan",
                handler(au.respond_to_finding, "code response action_plan due_on", actor=True),
                ("code", req("--response"), req("--action-plan"), req("--due-on")),
            ),
            "finding-close": (
                "close or accept a finding with a note",
                handler(au.close_finding, "code outcome on note", actor=True),
                ("code", req("--outcome"), req("--on"), req("--note")),
            ),
            "findings-overdue": (
                "open findings past due as of a date (exit 1 when any)",
                handler(au.overdue_findings, "as_of", bad_key="overdue"),
                (req("--as-of"),),
            ),
            "disclosure-item-add": (
                "add a disclosure checklist item to a definition",
                handler(
                    di.add_disclosure_item,
                    "code definition framework_ref requirement guidance",
                    actor=True,
                ),
                (
                    req("--code"),
                    req("--definition"),
                    req("--framework-ref"),
                    req("--requirement"),
                    "--guidance",
                ),
            ),
            "disclosure-item-list": (
                "disclosure checklist items",
                handler(di.list_disclosure_items, "definition status limit"),
                ("--definition", "--status", LIMIT),
            ),
            "disclosure-assess": (
                "assess one disclosure item for a report",
                handler(
                    di.assess_disclosure,
                    "report item status evidence_note on",
                    actor=True,
                ),
                (req("--report"), req("--item"), req("--status"), "--evidence-note", req("--on")),
            ),
            "disclosure-signoff": (
                "sign off an assessed item (not the assessor)",
                handler(di.signoff_disclosure, "report item on", actor=True),
                (req("--report"), req("--item"), req("--on")),
            ),
            "disclosure-reject": (
                "reject an assessment back to in-progress",
                handler(di.reject_disclosure, "report item reason", actor=True),
                (req("--report"), req("--item"), req("--reason")),
            ),
            "disclosure-checklist": (
                "disclosure checklist for a report (exit 1 unsigned)",
                handler(di.checklist, "report", ok_key="complete"),
                (req("--report"),),
            ),
            "overview": (
                "ESG overview for a period (exit 1 on gaps)",
                handler(ov.overview, "period_start period_end plant scopes", ok_key="complete"),
                (*PERIOD, req("--plant"), req("--scopes")),
            ),
            "trend": (
                "monthly emission trend (exit 1 on gaps)",
                _trend,
                (*PERIOD, req("--plant"), req("--scopes")),
            ),
        },
    )
    c.code_leaf(group, "target-retire", "retire a science-based target", tg.retire_target)
    c.code_leaf(
        group, "disclosure-item-retire", "retire a disclosure item", di.retire_disclosure_item
    )
