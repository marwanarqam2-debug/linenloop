"""International operations leaves: languages, scheduling, compliance.

Shares the ``intl`` group registered in :mod:`linenloop.cli.intl`.
Exit 1 is the negative answer: incomplete language coverage, a
render with English fallbacks, a window unscheduled or emptied by
DST on the stated date, UTC window conflicts, and compliance
figures carrying missing declarations, customs holds or language
gaps.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    intl_languages,
    intl_reports,
    intl_schedule,
    intl_translations,
    intl_windows,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req = c.required
LIMIT, PERIOD = c.LIMIT_ARG, c.PERIOD_ARGS
lg, sc, rp = intl_languages, intl_schedule, intl_reports
call = c.call_handler


def _render(db: Database, a: Args) -> Result:
    values = c.json_object(a.values, "render values") if a.values else {}
    result = intl_translations.render_template(db, a.template, a.language, values)
    return result, 0 if result["complete"] else 1


def register_ops(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "language-add": (
                "add a document language pack",
                call(
                    lg.add_language,
                    "code",
                    "name",
                    "native_name",
                    "direction",
                    actor=True,
                ),
                (
                    req("--code"),
                    req("--name"),
                    req("--native-name"),
                    c.defaulted("--direction", "ltr"),
                ),
            ),
            "template-add": (
                "add a document template with English source strings",
                call(lg.add_template, "code", "name", "document_kind", actor=True),
                (req("--code"), req("--name"), req("--document-kind")),
            ),
            "template-string-add": (
                "add an English source string to a template",
                call(
                    lg.add_template_string,
                    "template",
                    "key",
                    "text",
                    actor=True,
                ),
                (req("--template"), req("--key"), req("--text")),
            ),
            "translation-set": (
                "set one translated string (approval resets to draft)",
                call(
                    intl_translations.set_translation,
                    "template",
                    "language",
                    "key",
                    "text",
                    actor=True,
                ),
                (
                    req("--template"),
                    req("--language"),
                    req("--key"),
                    req("--text"),
                ),
            ),
            "translation-approve": (
                "approve a translation (not its translator)",
                call(
                    intl_translations.approve_translation,
                    "template",
                    "language",
                    "key",
                    "on",
                    actor=True,
                ),
                (
                    req("--template"),
                    req("--language"),
                    req("--key"),
                    req("--on"),
                ),
            ),
            "completeness": (
                "approved language coverage (exit 1 while incomplete)",
                call(
                    intl_translations.completeness,
                    "template",
                    "language",
                    negative_unless_key="complete",
                ),
                (req("--template"), req("--language")),
            ),
            "template-render": (
                "render a template in a language (exit 1 on English fallback)",
                _render,
                (
                    req("--template"),
                    req("--language"),
                    c.defaulted("--values", ""),
                ),
            ),
            "window-add": (
                "add a plant-local delivery window",
                call(
                    intl_windows.add_window,
                    "code",
                    "plant",
                    "country",
                    "weekdays",
                    "local_start",
                    "local_end",
                    "timezone",
                    actor=True,
                ),
                (
                    req("--code"),
                    req("--plant"),
                    req("--country"),
                    req("--weekdays"),
                    req("--local-start"),
                    req("--local-end"),
                    req("--timezone"),
                ),
            ),
            "window-list": (
                "delivery windows, optionally for one plant",
                call(intl_windows.list_windows, "plant", "limit"),
                ("--plant", LIMIT),
            ),
            "window-convert": (
                "convert a window on a date to UTC (exit 1 unscheduled)",
                call(
                    sc.convert_window,
                    "code",
                    "on",
                    negative_unless_key="scheduled",
                ),
                ("code", req("--on")),
            ),
            "window-conflicts": (
                "UTC window overlaps for a plant on a date (exit 1 on any)",
                call(
                    sc.window_conflicts,
                    "plant",
                    "on",
                    negative_unless_key="clear",
                ),
                (req("--plant"), req("--on")),
            ),
            "exception-add": (
                "close or override a window for one date",
                call(
                    intl_windows.add_exception,
                    "code",
                    "window",
                    "on",
                    "kind",
                    "local_start",
                    "local_end",
                    "reason",
                    actor=True,
                ),
                (
                    req("--code"),
                    req("--window"),
                    req("--on"),
                    req("--kind"),
                    c.defaulted("--local-start", ""),
                    c.defaulted("--local-end", ""),
                    req("--reason"),
                ),
            ),
            "report-generate": (
                "snapshot a compliance report for a period",
                call(
                    rp.generate_report,
                    "code",
                    "period_start",
                    "period_end",
                    "country",
                    actor=True,
                    negative_unless_key="complete",
                ),
                (req("--code"), *PERIOD, req("--country")),
            ),
            "report-show": (
                "one compliance report (exit 1 while it carries gaps)",
                call(rp.get_report, "code", negative_unless_key="complete"),
                ("code",),
            ),
            "report-finalise": (
                "finalise a compliance report (not its generator)",
                call(rp.finalise_report, "code", "on", actor=True),
                ("code", req("--on")),
            ),
            "overview": (
                "live compliance overview (exit 1 on gaps)",
                call(
                    rp.overview,
                    "period_start",
                    "period_end",
                    "country",
                    negative_unless_key="complete",
                ),
                (*PERIOD, req("--country")),
            ),
        },
    )
