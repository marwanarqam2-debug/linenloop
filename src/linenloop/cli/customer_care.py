"""Customer-facing command groups: notify, document, service, case.

Handlers are named functions and registrations are tables, so each
group reads as a catalogue: verb, help, handler, arguments.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from linenloop import cases, documents, notifications, outbox, service_levels
from linenloop.cli import common as c
from linenloop.db import Database
from linenloop.documents_html import render_html

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req = c.required
int_arg = c.integer
dft = c.defaulted
Args = argparse.Namespace
Result = tuple[Any, int]
LIMIT = int_arg("--limit", 500)
PERIOD = (req("--period-start"), req("--period-end"))


def _negative(rows: Sequence[object]) -> tuple[Sequence[object], int]:
    return rows, 1 if rows else 0


# --- notify handlers --------------------------------------------------------


def _template_add(db: Database, a: Args) -> Result:
    return notifications.add_template(
        db, c.actor_from(a), a.code, a.event, a.subject, a.body, a.channel
    ), 0


def _templates(db: Database, a: Args) -> Result:
    return notifications.list_templates(db, a.event, a.status, a.limit), 0


def _rule_add(db: Database, a: Args) -> Result:
    return notifications.add_rule(
        db, c.actor_from(a), a.code, a.event, a.template, a.role, a.channel, a.customer, a.lead_days
    ), 0


def _rules(db: Database, a: Args) -> Result:
    return notifications.list_rules(db, a.event, a.status, a.limit), 0


def _overdue(db: Database, a: Args) -> Result:
    return outbox.notify_overdue(db, c.actor_from(a), a.as_of), 0


def _outbox_list(db: Database, a: Args) -> Result:
    return outbox.list_messages(db, a.status, a.customer, a.event, a.limit), 0


def _message_show(db: Database, a: Args) -> Result:
    return outbox.get_message(db, a.code), 0


def _message_sent(db: Database, a: Args) -> Result:
    return outbox.mark_sent(db, c.actor_from(a), a.code, a.at), 0


def _message_failed(db: Database, a: Args) -> Result:
    return outbox.mark_failed(db, c.actor_from(a), a.code, a.reason), 0


def _notify_delivery(db: Database, a: Args) -> Result:
    return outbox.notify_delivery(db, c.actor_from(a), a.code), 0


def _notify_invoice(db: Database, a: Args) -> Result:
    return outbox.notify_invoice(db, c.actor_from(a), a.code), 0


def _outbox_summary(db: Database, a: Args) -> Result:
    return outbox.outbox_summary(db), 0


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


def _document_generate(db: Database, a: Args) -> Result:
    return documents.generate_document(
        db, c.actor_from(a), a.code, a.kind, a.entity, a.format, a.customer
    ), 0


def _document_show(db: Database, a: Args) -> Result:
    return documents.get_document(db, a.code), 0


def _document_preview(db: Database, a: Args) -> Result:
    document = documents.build_document(db, a.kind, a.entity, a.customer)
    renderers = {"text": documents.render_text, "html": render_html, "json": documents.render_json}
    return {"content": renderers[a.format](document)}, 0


def _documents_list(db: Database, a: Args) -> Result:
    return documents.list_documents(db, a.customer, a.kind, a.limit), 0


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


def _service_add(db: Database, a: Args) -> Result:
    return service_levels.add_service_level(
        db,
        c.actor_from(a),
        a.code,
        a.customer,
        a.contract,
        a.otif_target_bps,
        a.credit_bps_per_point,
        a.credit_cap_bps,
    ), 0


def _service_list(db: Database, a: Args) -> Result:
    return service_levels.list_service_levels(db, a.limit), 0


def _otif(db: Database, a: Args) -> Result:
    return service_levels.measure_otif(db, a.period_start, a.period_end, a.customer, a.contract), 0


def _otif_by_customer(db: Database, a: Args) -> Result:
    return service_levels.otif_by_customer(db, a.period_start, a.period_end), 0


def _service_assess(db: Database, a: Args) -> Result:
    return service_levels.assess_service_credit(
        db, c.actor_from(a), a.code, a.service_level, a.period_start, a.period_end
    ), 0


def _service_credits(db: Database, a: Args) -> Result:
    return service_levels.list_service_credits(db, a.status, a.limit), 0


def _service_apply(db: Database, a: Args) -> Result:
    return service_levels.apply_service_credit(
        db, c.actor_from(a), a.code, a.invoice, a.credit_note
    ), 0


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


def _case_open(db: Database, a: Args) -> Result:
    return cases.open_case(
        db,
        c.actor_from(a),
        a.code,
        a.customer,
        a.kind,
        a.subject,
        a.severity,
        a.description,
        a.site,
        a.delivery,
        a.invoice,
        a.assignee,
        a.opened_at,
    ), 0


def _case_assign(db: Database, a: Args) -> Result:
    return cases.assign_case(db, c.actor_from(a), a.code, a.assignee), 0


def _case_respond(db: Database, a: Args) -> Result:
    return cases.respond_case(db, c.actor_from(a), a.code, a.note, a.at), 0


def _case_status(db: Database, a: Args) -> Result:
    return cases.set_case_status(db, c.actor_from(a), a.code, a.status, a.note), 0


def _case_resolve(db: Database, a: Args) -> Result:
    return cases.resolve_case(db, c.actor_from(a), a.code, a.resolution, a.root_cause, a.at), 0


def _case_reopen(db: Database, a: Args) -> Result:
    return cases.reopen_case(db, c.actor_from(a), a.code, a.reason), 0


def _case_events(db: Database, a: Args) -> Result:
    return cases.case_events(db, a.code), 0


def _case_breaches(db: Database, a: Args) -> Result:
    return _negative(cases.sla_breaches(db, a.as_of))


def _case_ageing(db: Database, a: Args) -> Result:
    return cases.case_ageing(db, a.as_of), 0


def _case_summary(db: Database, a: Args) -> Result:
    return cases.case_summary(db, a.period_start, a.period_end), 0


def _cases_list(db: Database, a: Args) -> Result:
    return cases.list_cases(db, a.customer, a.status, a.severity, a.assignee, a.limit), 0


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
                _case_status,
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
