"""Notification templates and rules: who is told what, in what words.

Templates carry ``{placeholder}`` fields from a closed vocabulary per
event kind. A template naming a field the event cannot supply is
refused at creation, not discovered when the message renders blank in
front of a customer. Rules bind an event to a contact role and
channel, optionally for one customer; a customer-specific rule beats
the global one for the same event and role.
"""

from __future__ import annotations

import re
import string

from linenloop import validation as v
from linenloop.contacts import CONTACT_ROLES
from linenloop.customers import get_customer
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import ensure_new_code, fetch_by_code, optional_where

EVENT_KINDS = (
    "delivery_scheduled",
    "delivery_completed",
    "delivery_shortage",
    "invoice_issued",
    "invoice_overdue",
    "statement_ready",
    "case_opened",
    "case_resolved",
)
CHANNELS = ("email", "sms", "portal", "letter")

# Fields each event can supply to a template. Rendering with a missing
# field fails loudly; a template asking for an unsuppliable field is
# refused when written.
EVENT_FIELDS: dict[str, tuple[str, ...]] = {
    "delivery_scheduled": (
        "customer_name",
        "delivery_code",
        "scheduled_on",
        "site_name",
        "pieces",
    ),
    "delivery_completed": (
        "customer_name",
        "delivery_code",
        "scheduled_on",
        "site_name",
        "delivered_pieces",
        "collected_pieces",
    ),
    "delivery_shortage": (
        "customer_name",
        "delivery_code",
        "scheduled_on",
        "site_name",
        "shortage_pieces",
        "item_code",
    ),
    "invoice_issued": (
        "customer_name",
        "invoice_code",
        "total",
        "due_on",
        "period_end",
    ),
    "invoice_overdue": (
        "customer_name",
        "invoice_code",
        "balance",
        "due_on",
        "days_overdue",
    ),
    "statement_ready": ("customer_name", "period_end", "closing_balance"),
    "case_opened": ("customer_name", "case_code", "subject", "resolution_due"),
    "case_resolved": ("customer_name", "case_code", "subject", "resolution"),
}

_FORMATTER = string.Formatter()


def template_fields(text: str) -> tuple[str, ...]:
    """Placeholder names in a template, in order, duplicates removed."""
    fields: list[str] = []
    try:
        parsed = list(_FORMATTER.parse(text))
    except ValueError as exc:
        raise ValidationError(f"template is malformed: {exc}") from exc
    for _literal, field, spec, _conversion in parsed:
        if field is None:
            continue
        if not field.isidentifier() or spec:
            raise ValidationError(f"template placeholder {{{field}}} must be a plain field name")
        if field not in fields:
            fields.append(field)
    return tuple(fields)


def _check_template_text(event_kind: str, subject: str, body: str) -> None:
    allowed = EVENT_FIELDS[event_kind]
    for text, label in ((subject, "subject"), (body, "body")):
        for field in template_fields(text):
            if field not in allowed:
                raise ValidationError(
                    f"{label} uses {{{field}}}, which {event_kind} cannot supply; "
                    f"available: {', '.join(allowed)}"
                )


def render_template(text: str, values: dict[str, object]) -> str:
    """Render one template string; a missing value is an error."""
    missing = [field for field in template_fields(text) if field not in values]
    if missing:
        raise ValidationError(f"template needs values for: {', '.join(missing)}")
    return _FORMATTER.vformat(text, (), values)


@mutation
def add_template(
    db: Database,
    actor: str,
    code: str,
    event_kind: str,
    subject: str,
    body: str,
    channel: str = "email",
) -> Row:
    code = v.require_code(code, "template code")
    ensure_new_code(db, "notification_templates", code, "template")
    event_kind = v.require_choice(event_kind, EVENT_KINDS, "event kind")
    channel = v.require_choice(channel, CHANNELS, "channel")
    subject = v.require_text(subject, "subject", 300)
    body = v.require_text(body, "body", 5000)
    _check_template_text(event_kind, subject, body)
    cursor = db.execute(
        "INSERT INTO notification_templates (code, event_kind, channel, subject, body,"
        " created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (code, event_kind, channel, subject, body, utc_now()),
    )
    db.audit(
        actor,
        "notification.template",
        "notification_template",
        int(cursor.lastrowid or 0),
        {"code": code, "event": event_kind},
    )
    return get_template(db, code)


def get_template(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        "SELECT * FROM notification_templates WHERE code = ?",
        code,
        "notification template",
        "template code",
    )


def list_templates(
    db: Database, event_kind: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    if event_kind is not None:
        event_kind = v.require_choice(event_kind, EVENT_KINDS, "event kind")
    v.require_int(limit, "limit", 1, 10000)
    where, params = optional_where(("event_kind", event_kind), ("status", status))
    return db.query(
        f"SELECT * FROM notification_templates{where} ORDER BY code LIMIT ?",  # noqa: S608
        (*params, limit),
    )


@mutation
def retire_template(db: Database, actor: str, code: str) -> Row:
    template = get_template(db, code)
    if template["status"] == "retired":
        raise StateError(f"template {code} is already retired")
    in_use = db.query_one(
        "SELECT COUNT(*) AS n FROM notification_rules WHERE template_id = ? AND status = 'active'",
        (template["id"],),
    )
    if in_use and int(in_use["n"]) > 0:
        raise ConflictError(
            f"template {code} is used by {in_use['n']} active rule(s); retire those first"
        )
    db.execute(
        "UPDATE notification_templates SET status = 'retired' WHERE id = ?", (template["id"],)
    )
    db.audit(
        actor,
        "notification.template_retire",
        "notification_template",
        int(template["id"]),
        {"code": code},
    )
    return get_template(db, code)


_RULE_SELECT = (
    "SELECT r.*, t.code AS template_code, cu.code AS customer_code"
    " FROM notification_rules r"
    " JOIN notification_templates t ON t.id = r.template_id"
    " LEFT JOIN customers cu ON cu.id = r.customer_id"
)


@mutation
def add_rule(
    db: Database,
    actor: str,
    code: str,
    event_kind: str,
    template_code: str,
    contact_role: str = "operations",
    channel: str | None = None,
    customer_code: str | None = None,
    lead_days: int = 0,
) -> Row:
    """Bind an event to a template and contact role.

    One active rule per (event, role, customer-or-global): two rules
    for the same slot would send duplicate mail, so the second is
    refused and the operator retires the first deliberately.
    """
    code = v.require_code(code, "rule code")
    ensure_new_code(db, "notification_rules", code, "notification rule")
    event_kind = v.require_choice(event_kind, EVENT_KINDS, "event kind")
    contact_role = v.require_choice(contact_role, CONTACT_ROLES, "contact role")
    template = get_template(db, template_code)
    if template["status"] != "active":
        raise StateError(f"template {template_code} is {template['status']}")
    if template["event_kind"] != event_kind:
        raise ConflictError(
            f"template {template_code} is for {template['event_kind']}, not {event_kind}"
        )
    channel = v.require_choice(channel or str(template["channel"]), CHANNELS, "channel")
    v.require_int(lead_days, "lead days", 0, 90)
    customer_id = int(get_customer(db, customer_code)["id"]) if customer_code else None
    clash = db.query_one(
        "SELECT code FROM notification_rules WHERE event_kind = ? AND contact_role = ?"
        " AND channel = ? AND status = 'active'"
        " AND ((customer_id IS NULL AND ? IS NULL) OR customer_id = ?)",
        (event_kind, contact_role, channel, customer_id, customer_id),
    )
    if clash:
        raise ConflictError(
            f"rule {clash['code']} already covers {event_kind} for {contact_role}"
            f" by {channel}; retire it before adding another"
        )
    cursor = db.execute(
        "INSERT INTO notification_rules (code, event_kind, customer_id, contact_role,"
        " channel, template_id, lead_days, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            event_kind,
            customer_id,
            contact_role,
            channel,
            template["id"],
            lead_days,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "notification.rule",
        "notification_rule",
        int(cursor.lastrowid or 0),
        {"code": code, "event": event_kind},
    )
    return get_rule(db, code)


def get_rule(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, _RULE_SELECT + " WHERE r.code = ?", code, "notification rule", "rule code"
    )


def list_rules(
    db: Database, event_kind: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    if event_kind is not None:
        event_kind = v.require_choice(event_kind, EVENT_KINDS, "event kind")
    v.require_int(limit, "limit", 1, 10000)
    where, params = optional_where(("r.event_kind", event_kind), ("r.status", status))
    return db.query(f"{_RULE_SELECT}{where} ORDER BY r.code LIMIT ?", (*params, limit))


@mutation
def retire_rule(db: Database, actor: str, code: str) -> Row:
    rule = get_rule(db, code)
    if rule["status"] == "retired":
        raise StateError(f"rule {code} is already retired")
    db.execute("UPDATE notification_rules SET status = 'retired' WHERE id = ?", (rule["id"],))
    db.audit(
        actor, "notification.rule_retire", "notification_rule", int(rule["id"]), {"code": code}
    )
    return get_rule(db, code)


def rules_for(db: Database, event_kind: str, customer_id: int) -> list[Row]:
    """Active rules applying to a customer: theirs plus the globals.

    Where both a customer rule and a global rule cover the same role
    and channel, the customer rule wins and the global is suppressed
    for that customer -- that is what a customer-specific rule means.
    """
    rows = db.query(
        _RULE_SELECT + " WHERE r.event_kind = ? AND r.status = 'active'"
        " AND (r.customer_id IS NULL OR r.customer_id = ?)"
        " ORDER BY r.customer_id IS NULL, r.code",
        (event_kind, customer_id),
    )
    chosen: dict[tuple[str, str], Row] = {}
    for row in rows:
        chosen.setdefault((str(row["contact_role"]), str(row["channel"])), row)
    return [chosen[key] for key in sorted(chosen)]


_SAFE_RECIPIENT = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def recipient_for(contact: Row, channel: str) -> str:
    """The address a channel needs from a contact, or a loud refusal."""
    if channel == "email":
        email = str(contact["email"] or "")
        if not _SAFE_RECIPIENT.match(email):
            raise ValidationError(f"contact {contact['name']} has no usable email address")
        return email
    if channel == "sms":
        phone = str(contact["phone"] or "").strip()
        if not phone:
            raise ValidationError(f"contact {contact['name']} has no phone number for sms")
        return phone
    return str(contact["name"])
