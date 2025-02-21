"""Portal operations leaves: approvals, usage, SLA, notifications.

Shares the ``portal`` group registered in
:mod:`linenloop.cli.portal`. Exit 1 is the negative answer:
pending approvals that are overdue, an escalation run that raised
steps, a usage dashboard that does not reconcile, an SLA pack
missing its target, an overview with readiness gaps. Dates that
decisions depend on are explicit flags (``--on``, ``--as-of``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    portal_approvals,
    portal_delegations,
    portal_notifications,
    portal_overview,
    portal_sla,
    portal_usage,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.errors import ValidationError

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg = c.required, c.integer
LIMIT, PERIOD = c.LIMIT_ARG, c.PERIOD_ARGS
call = c.call_handler
ap, dg, us, sl, nt, ov = (
    portal_approvals,
    portal_delegations,
    portal_usage,
    portal_sla,
    portal_notifications,
    portal_overview,
)


def _pending(db: Database, a: Args) -> Result:
    rows = ap.pending_approvals(db, a.customer_code, a.as_of or "", a.limit)
    return rows, 1 if any(row["overdue"] for row in rows) else 0


def _escalate(db: Database, a: Args) -> Result:
    result = ap.escalate_overdue(db, c.actor_from(a), a.as_of)
    return result, 1 if result["count"] else 0


def _dashboard(db: Database, a: Args) -> Result:
    result = us.usage_dashboard(db, a.customer_code, a.period_start, a.period_end, a.site or "")
    return result, 0 if result["reconciled"] else 1


def _pack_show(db: Database, a: Args) -> Result:
    result = sl.get_pack(db, a.code)
    return result, 1 if result["meets_target"] == 0 else 0


def _pref_set(db: Database, a: Args) -> Result:
    if a.state not in ("on", "off"):
        raise ValidationError(f"--state must be on or off: {a.state!r}")
    result = nt.set_preference(
        db,
        c.actor_from(a),
        a.account,
        a.event,
        a.channel,
        a.state == "on",
        a.digest or "immediate",
        a.quiet_start or "",
        a.quiet_end or "",
    )
    return result, 0


def register_ops(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "policy-add": (
                "set an approval policy (thresholds, role, levels)",
                call(
                    dg.add_policy,
                    "code",
                    "customer_code",
                    "threshold_cents",
                    "threshold_pieces",
                    "role",
                    "effective_from",
                    actor=True,
                    kw={
                        "site_code": "site",
                        "levels": "levels",
                        "escalation_hours": "escalation_hours",
                        "effective_to": "effective_to",
                    },
                ),
                c.spec(
                    "code! customer-code! threshold-cents:int! threshold-pieces:int!",
                    "role! effective-from! site levels:int=1 escalation-hours:int=48",
                    "effective-to",
                ),
            ),
            "policy-list": (
                "approval policies",
                call(dg.list_policies, "customer_code", "status", "limit"),
                c.spec("customer-code status @limit"),
            ),
            "policy-retire": (
                "retire an approval policy",
                call(dg.retire_policy, "code", actor=True),
                c.spec("=code"),
            ),
            "delegation-add": (
                "delegate approval authority to another account",
                call(
                    dg.add_delegation,
                    "code",
                    "from_account",
                    "to_account",
                    "valid_from",
                    "valid_to",
                    "max_cents",
                    "reason",
                    actor=True,
                ),
                c.spec(
                    "code! from-account! to-account! valid-from! valid-to!",
                    "max-cents:int! reason!",
                ),
            ),
            "delegation-revoke": (
                "revoke a delegation",
                call(dg.revoke_delegation, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "order-submit": (
                "submit a draft order (auto-approve or approval chain)",
                call(ap.submit_order, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "approval-pending": (
                "pending approval steps (exit 1 when any overdue)",
                _pending,
                c.spec("customer-code as-of @limit"),
            ),
            "approval-decide": (
                "approve or reject the lowest pending step",
                call(
                    ap.decide_order,
                    "code",
                    "account",
                    "decision",
                    "on",
                    actor=True,
                    kw={"note": "note"},
                ),
                c.spec("=code account! decision! on! note"),
            ),
            "approval-escalate": (
                "escalate overdue approval steps (exit 1 when any raised)",
                _escalate,
                c.spec("as-of!"),
            ),
            "usage-dashboard": (
                "usage by site/item/month (exit 1 if unreconciled)",
                _dashboard,
                c.spec("customer-code! @period site"),
            ),
            "usage-snapshot": (
                "store a usage snapshot for a period",
                call(
                    us.snapshot_usage,
                    "code",
                    "customer_code",
                    "period_start",
                    "period_end",
                    actor=True,
                    kw={"site_code": "site"},
                ),
                c.spec("code! customer-code! @period site"),
            ),
            "sla-generate": (
                "generate a draft SLA pack (OTIF, shortages, credits)",
                call(
                    sl.generate_pack,
                    "code",
                    "customer_code",
                    "period_start",
                    "period_end",
                    actor=True,
                    kw={"site_code": "site"},
                ),
                c.spec("code! customer-code! @period site"),
            ),
            "sla-show": (
                "one SLA pack with delivery lines (exit 1 below target)",
                _pack_show,
                c.spec("=code"),
            ),
            "sla-publish": (
                "publish a draft SLA pack for the customer",
                call(sl.publish_pack, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "pref-set": (
                "set a notification preference",
                _pref_set,
                c.spec("account! event! channel! state! digest quiet-start quiet-end"),
            ),
            "pref-list": (
                "an account's notification preferences",
                call(nt.list_preferences, "account"),
                c.spec("account!"),
            ),
            "notify-queue": (
                "queue an event for a customer's active accounts",
                call(
                    nt.queue_notifications,
                    "prefix",
                    "customer_code",
                    "event",
                    "channel",
                    "subject",
                    "queued_at",
                    actor=True,
                    kw={"reference_code": "reference"},
                ),
                c.spec("prefix! customer-code! event! channel! subject! queued-at!", "reference"),
            ),
            "notify-list": (
                "queued and suppressed notifications",
                call(nt.list_notifications, "account", "status", "limit"),
                c.spec("account status @limit"),
            ),
            "overview": (
                "portal readiness for a customer (exit 1 on gaps)",
                call(
                    ov.portal_overview,
                    "customer_code",
                    "as_of",
                    negative_unless_key="ready",
                ),
                c.spec("customer-code! as-of!"),
            ),
        },
    )
