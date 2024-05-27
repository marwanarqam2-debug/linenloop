"""Customer-facing command groups: notify, document, service, case.

Handlers are named functions and registrations are tables, so each
group reads as a catalogue: verb, help, handler, arguments.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import cases, documents, notifications, outbox, service_levels
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.documents_html import render_html

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted
LIMIT, PERIOD = c.LIMIT_ARG, c.PERIOD_ARGS


# --- notify handlers --------------------------------------------------------


_template_add = c.call_handler(
    notifications.add_template, "code", "event", "subject", "body", "channel", actor=True
)


_templates = c.call_handler(notifications.list_templates, "event", "status", "limit")


_rule_add = c.call_handler(
    notifications.add_rule,
    "code",
    "event",
    "template",
    "role",
    "channel",
    "customer",
    "lead_days",
    actor=True,
)


_rules = c.call_handler(notifications.list_rules, "event", "status", "limit")


_overdue = c.call_handler(outbox.notify_overdue, "as_of", actor=True)


_outbox_list = c.call_handler(outbox.list_messages, "status", "customer", "event", "limit")


_message_show = c.call_handler(outbox.get_message, "code")


_message_sent = c.call_handler(outbox.mark_sent, "code", "at", actor=True)


_message_failed = c.call_handler(outbox.mark_failed, "code", "reason", actor=True)


_notify_delivery = c.call_handler(outbox.notify_delivery, "code", actor=True)


_notify_invoice = c.call_handler(outbox.notify_invoice, "code", actor=True)


_outbox_summary = c.call_handler(outbox.outbox_summary)


def _register_notify(groups: SubParsers) -> None:
    g = c.add_group(groups, "notify", "notification templates, rules and outbox")
    c.register_table(
        g,
        {
            "template-add": (
                "add a notification template",
                _template_add,
                (
                    req("--code"),
                    req("--event"),
                    req("--subject"),
                    req("--body"),
                    dft("--channel", "email"),
                ),
            ),
            "templates": (
                "list notification templates",
                _templates,
                ("--event", "--status", LIMIT),
            ),
            "rule-add": (
                "bind an event to a template and contact role",
                _rule_add,
                (
                    req("--code"),
                    req("--event"),
                    req("--template"),
                    dft("--role", "operations"),
                    "--channel",
                    "--customer",
                    int_arg("--lead-days", 0),
                ),
            ),
            "rules": ("list notification rules", _rules, ("--event", "--status", LIMIT)),
            "overdue": ("queue overdue reminders as of a date", _overdue, (req("--as-of"),)),
            "outbox": (
                "list outbox messages",
                _outbox_list,
                ("--status", "--customer", "--event", LIMIT),
            ),
            "show": ("show one outbox message", _message_show, ("code",)),
            "sent": ("mark a message sent by the transport", _message_sent, ("code", "--at")),
            "failed": ("record a transport failure", _message_failed, ("code", req("--reason"))),
            "summary": ("outbox counts by status and channel", _outbox_summary, ()),
            "delivery": ("queue delivery notifications", _notify_delivery, ("code",)),
            "invoice": ("queue an invoice-issued notification", _notify_invoice, ("code",)),
        },
    )
    c.code_leaf(
        g, "template-retire", "retire a notification template", notifications.retire_template
    )
    c.code_leaf(g, "rule-retire", "retire a notification rule", notifications.retire_rule)
    c.code_leaf(g, "requeue", "requeue a failed or dead message", outbox.requeue)


# --- document handlers ------------------------------------------------------


_document_generate = c.call_handler(
    documents.generate_document, "code", "kind", "entity", "format", "customer", actor=True
)


_document_show = c.call_handler(documents.get_document, "code")


def _document_preview(db: Database, a: Args) -> Result:
    document = documents.build_document(db, a.kind, a.entity, a.customer)
    renderers = {"text": documents.render_text, "html": render_html, "json": documents.render_json}
    return {"content": renderers[a.format](document)}, 0


_documents_list = c.call_handler(documents.list_documents, "customer", "kind", "limit")


def _register_documents(groups: SubParsers) -> None:
    g = c.add_group(groups, "document", "generated customer documents")
    c.register_table(
        g,
        {
            "generate": (
                "generate and store a document",
                _document_generate,
                (
                    req("--code"),
                    req("--kind"),
                    req("--entity"),
                    dft("--format", "text"),
                    "--customer",
                ),
            ),
            "show": ("show a stored document with its content", _document_show, ("code",)),
            "preview": (
                "render a document without storing it",
                _document_preview,
                (req("--kind"), req("--entity"), dft("--format", "text"), "--customer"),
            ),
        },
    )
    c.list_leaf(g, "list generated documents", _documents_list, "--customer", "--kind")


# --- service handlers -------------------------------------------------------


_service_add = c.call_handler(
    service_levels.add_service_level,
    "code",
    "customer",
    "contract",
    "otif_target_bps",
    "credit_bps_per_point",
    "credit_cap_bps",
    actor=True,
)


_service_list = c.call_handler(service_levels.list_service_levels, "limit")


_otif = c.call_handler(
    service_levels.measure_otif, "period_start", "period_end", "customer", "contract"
)


_otif_by_customer = c.call_handler(service_levels.otif_by_customer, "period_start", "period_end")


_service_assess = c.call_handler(
    service_levels.assess_service_credit,
    "code",
    "service_level",
    "period_start",
    "period_end",
    actor=True,
)


_service_credits = c.call_handler(service_levels.list_service_credits, "status", "limit")


_service_apply = c.call_handler(
    service_levels.apply_service_credit, "code", "invoice", "credit_note", actor=True
)


def _register_service(groups: SubParsers) -> None:
    g = c.add_group(groups, "service", "OTIF service levels and credits")
    c.register_table(
        g,
        {
            "add": (
                "add a service level",
                _service_add,
                (
                    req("--code"),
                    "--customer",
                    "--contract",
                    int_arg("--otif-target-bps", 9500),
                    int_arg("--credit-bps-per-point", 100),
                    int_arg("--credit-cap-bps", 1000),
                ),
            ),
            "otif": ("measure OTIF for a period", _otif, (*PERIOD, "--customer", "--contract")),
            "otif-by-customer": ("in-full counts by customer", _otif_by_customer, PERIOD),
            "assess": (
                "assess a period's service credit",
                _service_assess,
                (req("--code"), req("--service-level"), *PERIOD),
            ),
            "credits": ("list service credits", _service_credits, ("--status", LIMIT)),
            "apply": (
                "apply a credit as a credit note",
                _service_apply,
                ("code", req("--invoice"), req("--credit-note")),
            ),
        },
    )
    c.list_leaf(g, "list service levels", _service_list)
    c.code_leaf(
        g,
        "approve",
        "approve a service credit (second person)",
        service_levels.approve_service_credit,
    )


# --- case handlers ----------------------------------------------------------


_case_open = c.call_handler(
    cases.open_case,
    "code",
    "customer",
    "kind",
    "subject",
    "severity",
    "description",
    "site",
    "delivery",
    "invoice",
    "assignee",
    "opened_at",
    actor=True,
)


_case_assign = c.call_handler(cases.assign_case, "code", "assignee", actor=True)


_case_respond = c.call_handler(cases.respond_case, "code", "note", "at", actor=True)


_case_resolve = c.call_handler(
    cases.resolve_case, "code", "resolution", "root_cause", "at", actor=True
)


_case_reopen = c.call_handler(cases.reopen_case, "code", "reason", actor=True)


_case_events = c.call_handler(cases.case_events, "code")


def _case_breaches(db: Database, a: Args) -> Result:
    return c.negative(cases.sla_breaches(db, a.as_of))


_case_ageing = c.call_handler(cases.case_ageing, "as_of")


_case_summary = c.call_handler(cases.case_summary, "period_start", "period_end")


_cases_list = c.call_handler(
    cases.list_cases, "customer", "status", "severity", "assignee", "limit"
)


def _register_cases(groups: SubParsers) -> None:
    g = c.add_group(groups, "case", "complaint cases with SLA timers")
    c.register_table(
        g,
        {
            "open": (
                "open a complaint case",
                _case_open,
                (
                    req("--code"),
                    req("--customer"),
                    req("--kind"),
                    req("--subject"),
                    dft("--severity", "minor"),
                    dft("--description", ""),
                    "--site",
                    "--delivery",
                    "--invoice",
                    dft("--assignee", ""),
                    "--opened-at",
                ),
            ),
            "assign": ("assign a case", _case_assign, ("code", req("--assignee"))),
            "respond": (
                "record a customer response",
                _case_respond,
                ("code", req("--note"), "--at"),
            ),
            "status": (
                "move a case to a status",
                c.arg_status_extra_handler(cases.set_case_status, "note"),
                ("code", req("--status"), dft("--note", "")),
            ),
            "resolve": (
                "resolve a case with its root cause",
                _case_resolve,
                ("code", req("--resolution"), dft("--root-cause", ""), "--at"),
            ),
            "reopen": ("reopen a resolved case", _case_reopen, ("code", req("--reason"))),
            "events": ("case event history", _case_events, ("code",)),
            "breaches": (
                "SLA breaches as of a moment (exit 1 when any)",
                _case_breaches,
                (req("--as-of"),),
            ),
            "ageing": ("open cases by age and severity", _case_ageing, (req("--as-of"),)),
            "summary": ("cases by kind and severity for a period", _case_summary, PERIOD),
        },
    )
    c.show_leaf(g, "case", cases.get_case)
    c.list_leaf(g, "list cases", _cases_list, "--customer", "--status", "--severity", "--assignee")


def register(groups: SubParsers) -> None:
    _register_notify(groups)
    _register_documents(groups)
    _register_service(groups)
    _register_cases(groups)
