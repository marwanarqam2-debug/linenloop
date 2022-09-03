"""Notification outbox: queued messages, delivery log, retries.

Nothing here sends. The outbox is the contract with whatever transport
the operator runs: messages are queued rendered and addressed, the
transport reports sent or failed, and failures retry a bounded number
of times before parking as ``dead`` for a human. Dedupe keys make
re-running a generator (an overdue sweep, a delivery hook) safe: the
same event for the same recipient queues once, ever.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.billing import get_invoice
from linenloop.contacts import list_contacts
from linenloop.customers import get_customer
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.deliveries import get_delivery, list_delivery_lines
from linenloop.errors import StateError, ValidationError
from linenloop.money import format_cents
from linenloop.notifications import (
    EVENT_KINDS,
    get_template,
    recipient_for,
    render_template,
    rules_for,
)
from linenloop.records import fetch_by_code

OUTBOX_STATUSES = ("queued", "sent", "failed", "dead", "suppressed")
MAX_ATTEMPTS = 3

_SELECT = (
    "SELECT o.*, cu.code AS customer_code, r.code AS rule_code"
    " FROM notification_outbox o JOIN customers cu ON cu.id = o.customer_id"
    " LEFT JOIN notification_rules r ON r.id = o.rule_id"
)


def _next_code(db: Database) -> str:
    row = db.query_one("SELECT COUNT(*) AS n FROM notification_outbox")
    return f"MSG-{int(row['n']) + 1 if row else 1:06d}"


@mutation
def enqueue(
    db: Database,
    actor: str,
    event_kind: str,
    customer_code: str,
    values: dict[str, object],
    entity: str = "",
    entity_code: str = "",
) -> list[Row]:
    """Queue one event's messages for every applicable rule.

    Returns the queued (or already-queued) messages. A rule whose
    contact role has no primary contact, or whose contact lacks the
    channel address, queues a ``suppressed`` record naming the reason
    instead of vanishing -- silence should be a decision on record.
    """
    event_kind = v.require_choice(event_kind, EVENT_KINDS, "event kind")
    customer = get_customer(db, customer_code)
    values = {"customer_name": customer["name"], **values}
    queued: list[Row] = []
    for rule in rules_for(db, event_kind, int(customer["id"])):
        template = get_template(db, str(rule["template_code"]))
        subject = render_template(str(template["subject"]), values)
        body = render_template(str(template["body"]), values)
        contacts = [
            row
            for row in list_contacts(db, customer_code, str(rule["contact_role"]))
            if int(row["is_primary"]) == 1
        ]
        contact = contacts[0] if contacts else None
        status, recipient, reason = "queued", "", ""
        if contact is None:
            status = "suppressed"
            reason = f"no primary {rule['contact_role']} contact"
            recipient = f"({reason})"
        else:
            try:
                recipient = recipient_for(contact, str(rule["channel"]))
            except ValidationError as exc:
                status, reason, recipient = "suppressed", exc.message, "(unusable address)"
        dedupe = f"{event_kind}:{entity_code}:{rule['id']}:{recipient}"
        existing = db.query_one(_SELECT + " WHERE o.dedupe_key = ?", (dedupe,))
        if existing:
            queued.append(existing)
            continue
        code = _next_code(db)
        cursor = db.execute(
            "INSERT INTO notification_outbox (code, rule_id, event_kind, customer_id,"
            " contact_id, recipient, channel, subject, body, entity, entity_code,"
            " status, queued_at, failure_reason, dedupe_key, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                rule["id"],
                event_kind,
                customer["id"],
                contact["id"] if contact else None,
                recipient,
                rule["channel"],
                subject,
                body,
                entity,
                entity_code,
                status,
                utc_now(),
                reason,
                dedupe,
                utc_now(),
            ),
        )
        db.audit(
            actor,
            "notification.enqueue",
            "notification_outbox",
            int(cursor.lastrowid or 0),
            {"code": code, "event": event_kind},
        )
        queued.append(get_message(db, code))
    return queued


def get_message(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, _SELECT + " WHERE o.code = ?", code, "notification message", "message code"
    )


def list_messages(
    db: Database,
    status: str | None = None,
    customer_code: str | None = None,
    event_kind: str | None = None,
    limit: int = 500,
) -> list[Row]:
    if status is not None:
        status = v.require_choice(status, OUTBOX_STATUSES, "status")
    if event_kind is not None:
        event_kind = v.require_choice(event_kind, EVENT_KINDS, "event kind")
    v.require_int(limit, "limit", 1, 10000)
    return db.query(
        _SELECT + " WHERE (? IS NULL OR o.status = ?) AND (? IS NULL OR cu.code = ?)"
        " AND (? IS NULL OR o.event_kind = ?) ORDER BY o.id LIMIT ?",
        (status, status, customer_code, customer_code, event_kind, event_kind, limit),
    )


@mutation
def mark_sent(db: Database, actor: str, code: str, sent_at: str | None = None) -> Row:
    message = get_message(db, code)
    if message["status"] not in ("queued", "failed"):
        raise StateError(f"message {code} is {message['status']}; only queued/failed can send")
    stamp = v.parse_moment(sent_at, "sent at").isoformat() if sent_at else utc_now()
    db.execute(
        "UPDATE notification_outbox SET status = 'sent', sent_at = ?,"
        " attempts = attempts + 1, failure_reason = '' WHERE id = ?",
        (stamp, message["id"]),
    )
    db.audit(actor, "notification.sent", "notification_outbox", int(message["id"]), {"code": code})
    return get_message(db, code)


@mutation
def mark_failed(db: Database, actor: str, code: str, reason: str) -> Row:
    """Record a transport failure; the third failure parks the message."""
    message = get_message(db, code)
    if message["status"] not in ("queued", "failed"):
        raise StateError(f"message {code} is {message['status']}; it cannot fail now")
    attempts = int(message["attempts"]) + 1
    status = "dead" if attempts >= MAX_ATTEMPTS else "failed"
    db.execute(
        "UPDATE notification_outbox SET status = ?, attempts = ?, failure_reason = ? WHERE id = ?",
        (status, attempts, v.require_text(reason, "failure reason", 500), message["id"]),
    )
    db.audit(
        actor,
        "notification.failed",
        "notification_outbox",
        int(message["id"]),
        {"code": code, "attempts": attempts, "status": status},
    )
    return get_message(db, code)


@mutation
def requeue(db: Database, actor: str, code: str) -> Row:
    """Bring a dead or failed message back for another attempt cycle."""
    message = get_message(db, code)
    if message["status"] not in ("failed", "dead"):
        raise StateError(f"message {code} is {message['status']}; nothing to requeue")
    db.execute(
        "UPDATE notification_outbox SET status = 'queued', attempts = 0,"
        " failure_reason = '' WHERE id = ?",
        (message["id"],),
    )
    db.audit(
        actor, "notification.requeue", "notification_outbox", int(message["id"]), {"code": code}
    )
    return get_message(db, code)


def outbox_summary(db: Database) -> list[Row]:
    return db.query(
        "SELECT status, channel, COUNT(*) AS messages FROM notification_outbox"
        " GROUP BY status, channel ORDER BY status, channel"
    )


# --- event generators -------------------------------------------------------
# Each generator reads the domain record, builds template values from
# it, and enqueues. They are idempotent through the dedupe key.


@mutation
def notify_delivery(db: Database, actor: str, delivery_code: str) -> list[Row]:
    """Scheduled/completed/shortage messages for one delivery."""
    delivery = get_delivery(db, delivery_code)
    lines = list_delivery_lines(db, delivery_code)
    delivered = sum(
        int(line["quantity_actual"] or 0) for line in lines if line["kind"] == "deliver"
    )
    collected = sum(
        int(line["quantity_actual"] or 0) for line in lines if line["kind"] == "collect"
    )
    planned = sum(int(line["quantity_planned"]) for line in lines if line["kind"] == "deliver")
    site_name = ""
    contract = db.query_one(
        "SELECT s.name AS site_name FROM contracts c"
        " LEFT JOIN customer_sites s ON s.id = c.site_id WHERE c.id = ?",
        (delivery["contract_id"],),
    )
    if contract and contract["site_name"]:
        site_name = str(contract["site_name"])
    base: dict[str, object] = {
        "delivery_code": delivery_code,
        "scheduled_on": delivery["scheduled_on"],
        "site_name": site_name,
        "pieces": planned,
        "delivered_pieces": delivered,
        "collected_pieces": collected,
    }
    messages: list[Row] = []
    if delivery["status"] in ("planned", "picked", "dispatched"):
        messages += enqueue(
            db,
            actor,
            "delivery_scheduled",
            str(delivery["customer_code"]),
            base,
            "delivery",
            delivery_code,
        )
    if delivery["status"] == "delivered":
        messages += enqueue(
            db,
            actor,
            "delivery_completed",
            str(delivery["customer_code"]),
            base,
            "delivery",
            delivery_code,
        )
        short_lines = [
            line
            for line in lines
            if line["kind"] == "deliver"
            and int(line["quantity_actual"] or 0) < int(line["quantity_planned"])
        ]
        for line in short_lines:
            values = {
                **base,
                "shortage_pieces": int(line["quantity_planned"])
                - int(line["quantity_actual"] or 0),
                "item_code": line["item_code"],
            }
            messages += enqueue(
                db,
                actor,
                "delivery_shortage",
                str(delivery["customer_code"]),
                values,
                "delivery",
                f"{delivery_code}:{line['item_code']}",
            )
    return messages


@mutation
def notify_invoice(db: Database, actor: str, invoice_code: str) -> list[Row]:
    invoice = get_invoice(db, invoice_code)
    if invoice["status"] not in ("issued", "overdue", "part_paid"):
        raise StateError(
            f"invoice {invoice_code} is {invoice['status']}; customers are told at issue"
        )
    values: dict[str, object] = {
        "invoice_code": invoice_code,
        "total": format_cents(int(invoice["total_cents"])),
        "balance": format_cents(int(invoice["balance_cents"])),
        "due_on": invoice["due_on"] or "",
        "period_end": invoice["period_end"],
    }
    return enqueue(
        db, actor, "invoice_issued", str(invoice["customer_code"]), values, "invoice", invoice_code
    )


@mutation
def notify_overdue(db: Database, actor: str, as_of: str) -> list[Row]:
    """Overdue reminders for every issued invoice past its due date.

    The dedupe key includes the as-of date in the entity code, so a
    weekly sweep reminds weekly while a same-day rerun queues nothing.
    """
    day = v.parse_date(as_of, "as of")
    rows = db.query(
        "SELECT inv.code, cu.code AS customer_code, inv.due_on,"
        " inv.total_cents - COALESCE((SELECT SUM(amount_cents) FROM payments p"
        "   WHERE p.invoice_id = inv.id), 0) AS balance_cents"
        " FROM invoices inv JOIN customers cu ON cu.id = inv.customer_id"
        " WHERE inv.status IN ('issued', 'overdue', 'part_paid')"
        " AND inv.due_on IS NOT NULL AND inv.due_on < ? ORDER BY inv.code",
        (day.isoformat(),),
    )
    messages: list[Row] = []
    for row in rows:
        if int(row["balance_cents"]) <= 0:
            continue
        due = date.fromisoformat(str(row["due_on"]))
        values: dict[str, object] = {
            "invoice_code": row["code"],
            "balance": format_cents(int(row["balance_cents"])),
            "due_on": row["due_on"],
            "days_overdue": (day - due).days,
        }
        messages += enqueue(
            db,
            actor,
            "invoice_overdue",
            str(row["customer_code"]),
            values,
            "invoice",
            f"{row['code']}@{day.isoformat()}",
        )
    return messages
