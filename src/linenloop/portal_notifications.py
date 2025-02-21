"""Portal notification preferences and the queued-notification log.

Preferences are per account, event kind and channel: enabled or
not, a digest cadence, and optional quiet hours. Queueing an event
for a customer walks its active accounts, applies each account's
preference for that event and channel, and records one row per
account -- queued, or suppressed with the reason named (preference
off, digest held, quiet hours). An account with no preference row
for an event is treated as opted in at immediate cadence on email
and in-app, opted out on SMS: the defaults are stated here and in
the guide, never buried.

Nothing is sent. This round records what would be sent and why it
was held; a deployment wires its own mailer or SMS gateway to the
queue and marks rows sent outside this schema's status set, which
deliberately has no ``sent`` value to fake.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ValidationError
from linenloop.portal_common import (
    EVENT_KINDS,
    audit,
    create_row,
    customer_row,
    fetch_account,
    insert_child_row,
    list_rows,
    parse_moment_text,
    stamp,
)

CHANNELS = ("email", "sms", "in_app")
DIGESTS = ("immediate", "daily", "weekly", "off")
_DEFAULT_ON = ("email", "in_app")

_SELECT = (
    "SELECT x.*, a.code AS account_code, cu.code AS customer_code"
    " FROM portal_notifications x JOIN portal_accounts a ON a.id = x.account_id"
    " JOIN customers cu ON cu.id = x.customer_id"
)


@mutation
def set_preference(
    db: Database,
    actor: str,
    account_code: str,
    event_kind: str,
    channel: str,
    enabled: bool,
    digest: str = "immediate",
    quiet_start: str = "",
    quiet_end: str = "",
) -> dict[str, object]:
    """Create or replace one account's preference for an event/channel."""
    event_kind = v.require_choice(event_kind, EVENT_KINDS, "event kind")
    channel = v.require_choice(channel, CHANNELS, "channel")
    digest = v.require_choice(digest, DIGESTS, "digest")
    if type(enabled) is not bool:
        raise ValidationError(f"enabled must be true or false: {enabled!r}")
    if bool(quiet_start) != bool(quiet_end):
        raise ValidationError("quiet hours need both a start and an end, or neither")
    start = v.require_time(quiet_start, "quiet start") if quiet_start else ""
    end = v.require_time(quiet_end, "quiet end") if quiet_end else ""
    if start and start == end:
        raise ValidationError("quiet hours must span some part of the day")
    if not enabled and digest != "off":
        digest = "off"
    account = fetch_account(db, account_code)
    existing = db.query_one(
        "SELECT id FROM portal_notification_prefs"
        " WHERE account_id = ? AND event_kind = ? AND channel = ?",
        (account["id"], event_kind, channel),
    )
    values = {
        "enabled": 1 if enabled else 0,
        "digest": digest,
        "quiet_start": start,
        "quiet_end": end,
        "updated_by": actor,
        "updated_at": stamp(),
    }
    if existing:
        db.execute(
            "UPDATE portal_notification_prefs SET enabled = ?, digest = ?,"
            " quiet_start = ?, quiet_end = ?, updated_by = ?, updated_at = ?"
            " WHERE id = ?",
            (*values.values(), existing["id"]),
        )
        pref_id = int(existing["id"])
    else:
        pref_id = insert_child_row(
            db,
            "portal_notification_prefs",
            {
                "account_id": int(account["id"]),
                "event_kind": event_kind,
                "channel": channel,
                **values,
            },
        )
    audit(
        db,
        actor,
        "portal_notification_pref.set",
        "portal_notification_pref",
        pref_id,
        {"account": account_code, "event": event_kind, "channel": channel},
    )
    return list_preferences(db, account_code)


def list_preferences(db: Database, account_code: str) -> dict[str, object]:
    account = fetch_account(db, account_code)
    rows = db.query(
        "SELECT event_kind, channel, enabled, digest, quiet_start, quiet_end"
        " FROM portal_notification_prefs WHERE account_id = ?"
        " ORDER BY event_kind, channel",
        (account["id"],),
    )
    return {"account": account_code, "preferences": rows}


def _in_quiet_hours(moment_time: str, start: str, end: str) -> bool:
    if not start:
        return False
    if start < end:
        return start <= moment_time < end
    return moment_time >= start or moment_time < end


def _decision(pref: Row | None, channel: str, moment_time: str) -> tuple[str, str]:
    """(status, suppress_reason) for one account under its preference."""
    if pref is None:
        if channel in _DEFAULT_ON:
            return "queued", ""
        return "suppressed", "no preference: sms defaults off"
    if not int(pref["enabled"]) or pref["digest"] == "off":
        return "suppressed", "preference off"
    if pref["digest"] in ("daily", "weekly"):
        return "suppressed", f"held for {pref['digest']} digest"
    if _in_quiet_hours(moment_time, str(pref["quiet_start"]), str(pref["quiet_end"])):
        return "suppressed", "quiet hours"
    return "queued", ""


@mutation
def queue_notifications(
    db: Database,
    actor: str,
    code_prefix: str,
    customer_code: str,
    event_kind: str,
    channel: str,
    subject: str,
    queued_at: str,
    reference_code: str = "",
) -> dict[str, object]:
    """Queue one event for every active account of a customer.

    Each account gets a row coded ``<prefix>-<account code>``;
    suppressed rows are recorded with their reason, never dropped,
    so "why was I not told" always has an answer in the log.
    """
    event_kind = v.require_choice(event_kind, EVENT_KINDS, "event kind")
    channel = v.require_choice(channel, CHANNELS, "channel")
    prefix = v.require_code(code_prefix, "notification code prefix")
    subject = v.require_text(subject, "subject")
    queued_day, queued_time = parse_moment_text(queued_at, "queued at")
    customer = customer_row(db, customer_code)
    accounts = db.query(
        "SELECT a.id, a.code, p.enabled, p.digest, p.quiet_start, p.quiet_end,"
        " p.id AS pref_id FROM portal_accounts a"
        " LEFT JOIN portal_notification_prefs p ON p.account_id = a.id"
        " AND p.event_kind = ? AND p.channel = ?"
        " WHERE a.customer_id = ? AND a.status = 'active' ORDER BY a.code",
        (event_kind, channel, customer["id"]),
    )
    rows: list[dict[str, object]] = []
    for account in accounts:
        pref = account if account["pref_id"] is not None else None
        status, reason = _decision(pref, channel, queued_time)
        code = f"{prefix}-{account['code']}"
        create_row(
            db,
            actor,
            "portal_notifications",
            "portal_notification",
            "portal notification",
            {
                "code": code,
                "account_id": int(account["id"]),
                "customer_id": int(customer["id"]),
                "event_kind": event_kind,
                "channel": channel,
                "subject": subject,
                "reference_code": v.optional_text(reference_code, "reference code", 64),
                "status": status,
                "suppress_reason": reason,
                "queued_on": queued_day.isoformat(),
                "created_by": actor,
                "created_at": stamp(),
            },
            {"code": code, "event": event_kind, "status": status},
        )
        rows.append({"code": code, "account": account["code"], "status": status, "reason": reason})
    return {
        "customer_code": customer_code,
        "event_kind": event_kind,
        "channel": channel,
        "queued": sum(1 for row in rows if row["status"] == "queued"),
        "suppressed": sum(1 for row in rows if row["status"] == "suppressed"),
        "notifications": rows,
    }


def list_notifications(
    db: Database,
    account_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    if status is not None:
        status = v.require_choice(status, ("queued", "suppressed"), "status")
    return list_rows(db, _SELECT, "x.code", limit, ("a.code", account_code), ("x.status", status))
