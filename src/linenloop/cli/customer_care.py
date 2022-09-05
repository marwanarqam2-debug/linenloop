"""Customer-facing command groups: notify, document, service, case."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from typing import TYPE_CHECKING

from linenloop import cases, documents, notifications, outbox, service_levels
from linenloop.cli import common as c
from linenloop.db import Database
from linenloop.documents_html import render_html

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req = c.required
int_arg = c.integer


def _register_notify(groups: SubParsers) -> None:
    group = c.add_group(groups, "notify", "notification templates, rules and outbox")
    c.leaves(
        group,
        (
            "template-add",
            "add a notification template",
            lambda db, a: (
                notifications.add_template(
                    db, c.actor_from(a), a.code, a.event, a.subject, a.body, a.channel
                ),
                0,
            ),
            (
                req("--code"),
                req("--event"),
                req("--subject"),
                req("--body"),
                c.defaulted("--channel", "email"),
            ),
        ),
        (
            "templates",
            "list notification templates",
            lambda db, a: (notifications.list_templates(db, a.event, a.status, a.limit), 0),
            ("--event", "--status", int_arg("--limit", 500)),
        ),
        (
            "template-retire",
            "retire a notification template",
            lambda db, a: (notifications.retire_template(db, c.actor_from(a), a.code), 0),
            ("code",),
        ),
        (
            "rule-add",
            "bind an event to a template and contact role",
            lambda db, a: (
                notifications.add_rule(
                    db,
                    c.actor_from(a),
                    a.code,
                    a.event,
                    a.template,
                    a.role,
                    a.channel,
                    a.customer,
                    a.lead_days,
                ),
                0,
            ),
            (
                req("--code"),
                req("--event"),
                req("--template"),
                c.defaulted("--role", "operations"),
                "--channel",
                "--customer",
                int_arg("--lead-days", 0),
            ),
        ),
        (
            "rules",
            "list notification rules",
            lambda db, a: (notifications.list_rules(db, a.event, a.status, a.limit), 0),
            ("--event", "--status", int_arg("--limit", 500)),
        ),
        (
            "rule-retire",
            "retire a notification rule",
            lambda db, a: (notifications.retire_rule(db, c.actor_from(a), a.code), 0),
            ("code",),
        ),
        (
            "delivery",
            "queue delivery notifications",
            lambda db, a: (outbox.notify_delivery(db, c.actor_from(a), a.code), 0),
            ("code",),
        ),
        (
            "invoice",
            "queue an invoice-issued notification",
            lambda db, a: (outbox.notify_invoice(db, c.actor_from(a), a.code), 0),
            ("code",),
        ),
        (
            "overdue",
            "queue overdue reminders as of a date",
            lambda db, a: (outbox.notify_overdue(db, c.actor_from(a), a.as_of), 0),
            (req("--as-of"),),
        ),
        (
            "outbox",
            "list outbox messages",
            lambda db, a: (
                outbox.list_messages(db, a.status, a.customer, a.event, a.limit),
                0,
            ),
            ("--status", "--customer", "--event", int_arg("--limit", 500)),
        ),
        (
            "show",
            "show one outbox message",
            lambda db, a: (outbox.get_message(db, a.code), 0),
            ("code",),
        ),
        (
            "sent",
            "mark a message sent by the transport",
            lambda db, a: (outbox.mark_sent(db, c.actor_from(a), a.code, a.at), 0),
            ("code", "--at"),
        ),
        (
            "failed",
            "record a transport failure",
            lambda db, a: (outbox.mark_failed(db, c.actor_from(a), a.code, a.reason), 0),
            ("code", req("--reason")),
        ),
        (
            "requeue",
            "requeue a failed or dead message",
            lambda db, a: (outbox.requeue(db, c.actor_from(a), a.code), 0),
            ("code",),
        ),
        (
            "summary",
            "outbox counts by status and channel",
            lambda db, a: (outbox.outbox_summary(db), 0),
            (),
        ),
    )


def _register_documents(groups: SubParsers) -> None:
    group = c.add_group(groups, "document", "generated customer documents")
    c.leaves(
        group,
        (
            "generate",
            "generate and store a document",
            lambda db, a: (
                documents.generate_document(
                    db, c.actor_from(a), a.code, a.kind, a.entity, a.format, a.customer
                ),
                0,
            ),
            (
                req("--code"),
                req("--kind"),
                req("--entity"),
                c.defaulted("--format", "text"),
                "--customer",
            ),
        ),
        (
            "show",
            "show a stored document with its content",
            lambda db, a: (documents.get_document(db, a.code), 0),
            ("code",),
        ),
        (
            "preview",
            "render a document without storing it",
            lambda db, a: (
                {"content": _preview(db, a)},
                0,
            ),
            (req("--kind"), req("--entity"), c.defaulted("--format", "text"), "--customer"),
        ),
    )
    c.list_leaf(
        group,
        "list generated documents",
        lambda db, a: (documents.list_documents(db, a.customer, a.kind, a.limit), 0),
        "--customer",
        "--kind",
    )


def _preview(db: Database, a: argparse.Namespace) -> str:
    document = documents.build_document(db, a.kind, a.entity, a.customer)
    renderers = {
        "text": documents.render_text,
        "html": render_html,
        "json": documents.render_json,
    }
    return renderers[a.format](document)


def _register_service(groups: SubParsers) -> None:
    group = c.add_group(groups, "service", "OTIF service levels and credits")
    c.leaves(
        group,
        (
            "add",
            "add a service level",
            lambda db, a: (
                service_levels.add_service_level(
                    db,
                    c.actor_from(a),
                    a.code,
                    a.customer,
                    a.contract,
                    a.otif_target_bps,
                    a.credit_bps_per_point,
                    a.credit_cap_bps,
                ),
                0,
            ),
            (
                req("--code"),
                "--customer",
                "--contract",
                int_arg("--otif-target-bps", 9500),
                int_arg("--credit-bps-per-point", 100),
                int_arg("--credit-cap-bps", 1000),
            ),
        ),
        (
            "list",
            "list service levels",
            lambda db, a: (service_levels.list_service_levels(db, a.limit), 0),
            (int_arg("--limit", 500),),
        ),
        (
            "otif",
            "measure OTIF for a period",
            lambda db, a: (
                service_levels.measure_otif(
                    db, a.period_start, a.period_end, a.customer, a.contract
                ),
                0,
            ),
            (req("--period-start"), req("--period-end"), "--customer", "--contract"),
        ),
        (
            "otif-by-customer",
            "in-full counts by customer",
            lambda db, a: (service_levels.otif_by_customer(db, a.period_start, a.period_end), 0),
            (req("--period-start"), req("--period-end")),
        ),
        (
            "assess",
            "assess a period's service credit",
            lambda db, a: (
                service_levels.assess_service_credit(
                    db,
                    c.actor_from(a),
                    a.code,
                    a.service_level,
                    a.period_start,
                    a.period_end,
                ),
                0,
            ),
            (req("--code"), req("--service-level"), req("--period-start"), req("--period-end")),
        ),
        (
            "credits",
            "list service credits",
            lambda db, a: (service_levels.list_service_credits(db, a.status, a.limit), 0),
            ("--status", int_arg("--limit", 500)),
        ),
        (
            "approve",
            "approve a service credit (second person)",
            lambda db, a: (service_levels.approve_service_credit(db, c.actor_from(a), a.code), 0),
            ("code",),
        ),
        (
            "apply",
            "apply a credit as a credit note",
            lambda db, a: (
                service_levels.apply_service_credit(
                    db, c.actor_from(a), a.code, a.invoice, a.credit_note
                ),
                0,
            ),
            ("code", req("--invoice"), req("--credit-note")),
        ),
    )


def _register_cases(groups: SubParsers) -> None:
    group = c.add_group(groups, "case", "complaint cases with SLA timers")
    c.leaves(
        group,
        (
            "open",
            "open a complaint case",
            lambda db, a: (
                cases.open_case(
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
                ),
                0,
            ),
            (
                req("--code"),
                req("--customer"),
                req("--kind"),
                req("--subject"),
                c.defaulted("--severity", "minor"),
                c.defaulted("--description", ""),
                "--site",
                "--delivery",
                "--invoice",
                c.defaulted("--assignee", ""),
                "--opened-at",
            ),
        ),
        ("show", "show one case", lambda db, a: (cases.get_case(db, a.code), 0), ("code",)),
        (
            "assign",
            "assign a case",
            lambda db, a: (cases.assign_case(db, c.actor_from(a), a.code, a.assignee), 0),
            ("code", req("--assignee")),
        ),
        (
            "respond",
            "record a customer response",
            lambda db, a: (cases.respond_case(db, c.actor_from(a), a.code, a.note, a.at), 0),
            ("code", req("--note"), "--at"),
        ),
        (
            "status",
            "move a case to a status",
            lambda db, a: (
                cases.set_case_status(db, c.actor_from(a), a.code, a.status, a.note),
                0,
            ),
            ("code", req("--status"), c.defaulted("--note", "")),
        ),
        (
            "resolve",
            "resolve a case with its root cause",
            lambda db, a: (
                cases.resolve_case(db, c.actor_from(a), a.code, a.resolution, a.root_cause, a.at),
                0,
            ),
            ("code", req("--resolution"), c.defaulted("--root-cause", ""), "--at"),
        ),
        (
            "reopen",
            "reopen a resolved case",
            lambda db, a: (cases.reopen_case(db, c.actor_from(a), a.code, a.reason), 0),
            ("code", req("--reason")),
        ),
        (
            "events",
            "case event history",
            lambda db, a: (cases.case_events(db, a.code), 0),
            ("code",),
        ),
        (
            "breaches",
            "SLA breaches as of a moment (exit 1 when any)",
            lambda db, a: _negative(cases.sla_breaches(db, a.as_of)),
            (req("--as-of"),),
        ),
        (
            "ageing",
            "open cases by age and severity",
            lambda db, a: (cases.case_ageing(db, a.as_of), 0),
            (req("--as-of"),),
        ),
        (
            "summary",
            "cases by kind and severity for a period",
            lambda db, a: (cases.case_summary(db, a.period_start, a.period_end), 0),
            (req("--period-start"), req("--period-end")),
        ),
    )
    c.list_leaf(
        group,
        "list cases",
        lambda db, a: (
            cases.list_cases(db, a.customer, a.status, a.severity, a.assignee, a.limit),
            0,
        ),
        "--customer",
        "--status",
        "--severity",
        "--assignee",
    )


def _negative(rows: Sequence[object]) -> tuple[Sequence[object], int]:
    return rows, 1 if rows else 0


def register(groups: SubParsers) -> None:
    _register_notify(groups)
    _register_documents(groups)
    _register_service(groups)
    _register_cases(groups)
