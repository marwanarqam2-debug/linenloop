"""Approval command groups: approval, sod, sla."""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import approvals, inbox, sla, sod
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted
LIMIT, PERIOD = c.LIMIT_ARG, c.PERIOD_ARGS


# -- approval -------------------------------------------------------------


def _ap_request(db: Database, a: Args) -> Result:
    return approvals.request_approval(
        db,
        c.actor_from(a),
        a.code,
        a.kind,
        a.entity,
        amount_cents=a.amount_cents if a.amount_cents >= 0 else None,
        reason=a.reason,
        required_approvals=a.required_approvals or None,
        expires_on=a.expires_on,
        instance_code=a.instance or "",
    ), 0


_ap_decide = c.call_handler(
    approvals.decide,
    "code",
    "decision",
    actor=True,
    kw={"note": "note", "on_behalf_of": "on_behalf_of"},
)


_ap_withdraw = c.call_handler(approvals.withdraw, "code", "reason", actor=True)


_ap_show = c.call_handler(approvals.get_request, "code")


_ap_list = c.call_handler(approvals.list_requests, "status", "kind", "requested_by", "limit")


_ap_inbox = c.call_handler(inbox.inbox_for, "person", "as_of")


_ap_expire = c.call_handler(approvals.expire_overdue, "as_of", actor=True, negative_key="expired")


_ap_ageing = c.call_handler(inbox.ageing_report, "as_of")


_ap_workload = c.call_handler(inbox.workload_by_approver)


_ap_latency = c.call_handler(inbox.decision_latency, "kind")


_ap_rates = c.call_handler(inbox.approval_rates)


_ap_bottlenecks = c.call_handler(inbox.bottleneck_states, "as_of")


def _register_approval(groups: SubParsers) -> None:
    g = c.add_group(groups, "approval", "approval requests, decisions and inbox")
    c.register_table(
        g,
        {
            "request": (
                "request approval for an entity",
                _ap_request,
                (
                    req("--code"),
                    req("--kind"),
                    req("--entity"),
                    int_arg("--amount-cents", -1),
                    dft("--reason", ""),
                    int_arg("--required-approvals", 0),
                    "--expires-on",
                    "--instance",
                ),
            ),
            "decide": (
                "approve or reject a request",
                _ap_decide,
                ("code", req("--decision"), dft("--note", ""), "--on-behalf-of"),
            ),
            "withdraw": (
                "withdraw your own pending request",
                _ap_withdraw,
                ("code", dft("--reason", "")),
            ),
            "show": ("show a request with its decisions", _ap_show, ("code",)),
            "inbox": (
                "pending requests a person can decide",
                _ap_inbox,
                (req("--person"), req("--as-of")),
            ),
            "expire": (
                "expire overdue requests (exit 1 when any expired)",
                _ap_expire,
                (req("--as-of"),),
            ),
            "ageing": ("pending requests by age bucket", _ap_ageing, (req("--as-of"),)),
            "workload": ("decisions carried per approver", _ap_workload, ()),
            "latency": ("decision latency median and p90 hours", _ap_latency, ("--kind",)),
            "rates": ("approval rates by kind and requester", _ap_rates, ()),
            "bottlenecks": ("instance states by average wait", _ap_bottlenecks, (req("--as-of"),)),
        },
    )
    c.list_leaf(g, "list approval requests", _ap_list, "--status", "--kind", "--requested-by")


# -- sod ------------------------------------------------------------------


_sod_add = c.call_handler(
    sod.add_sod_rule, "code", "kind", "action_a", "action_b", "severity", actor=True
)


_sod_rules = c.call_handler(sod.list_sod_rules, "kind", "status", "limit")


_sod_retire = c.call_handler(sod.retire_sod_rule, "code", actor=True)


def _sod_check(db: Database, a: Args) -> Result:
    conflicts = sod.check_sod(db, a.actor_person, a.kind, a.entity, a.action)
    return conflicts, 1 if conflicts else 0


def _sod_violations(db: Database, a: Args) -> Result:
    rows = sod.sod_violations(db, a.period_start, a.period_end)
    return rows, 1 if rows else 0


def _sod_strict(db: Database, a: Args) -> Result:
    if a.set is None:
        return {"strict_actor_mode": sod.strict_actor_mode(db)}, 0
    return sod.set_strict_actor_mode(db, c.actor_from(a), a.set == "on"), 0


def _register_sod(groups: SubParsers) -> None:
    g = c.add_group(groups, "sod", "segregation of duties rules and checks")
    c.register_table(
        g,
        {
            "add": (
                "add a SoD rule pairing two actions",
                _sod_add,
                (
                    req("--code"),
                    req("--kind"),
                    req("--action-a"),
                    req("--action-b"),
                    dft("--severity", "block"),
                ),
            ),
            "retire": ("retire a SoD rule", _sod_retire, ("code",)),
            "check": (
                "conflicts for an actor action (exit 1 when any)",
                _sod_check,
                (req("--actor-person"), req("--kind"), req("--entity"), req("--action")),
            ),
            "violations": (
                "SoD pairs completed in a period (exit 1 when any)",
                _sod_violations,
                PERIOD,
            ),
            "strict-mode": ("show or set strict actor mode", _sod_strict, ("--set",)),
            "rules": ("list SoD rules", _sod_rules, ("--kind", "--status", LIMIT)),
        },
    )


# -- sla ------------------------------------------------------------------


def _sla_breaches(db: Database, a: Args) -> Result:
    rows = sla.sla_breaches(db, a.as_of)
    return rows, 1 if rows else 0


_sla_clocks = c.call_handler(sla.sla_clocks, "as_of")


_sla_escalate = c.call_handler(sla.run_escalations, "as_of", actor=True, negative_key="created")


_sla_events = c.call_handler(sla.list_escalations, "ref_kind", "unacknowledged", "limit")


_sla_ack = c.call_handler(sla.acknowledge_escalation, "event_id", "at", actor=True)


def _register_sla(groups: SubParsers) -> None:
    g = c.add_group(groups, "sla", "approval SLA clocks and escalations")
    c.register_table(
        g,
        {
            "breaches": (
                "clocks at warn level or worse (exit 1 when any)",
                _sla_breaches,
                (req("--as-of"),),
            ),
            "clocks": ("all live SLA clocks", _sla_clocks, (req("--as-of"),)),
            "escalate": (
                "run the escalation sweep (exit 1 when events created)",
                _sla_escalate,
                (req("--as-of"),),
            ),
            "events": (
                "list escalation events",
                _sla_events,
                ("--ref-kind", c.flag("--unacknowledged"), LIMIT),
            ),
            "ack": ("acknowledge an escalation event", _sla_ack, (int_arg("--event-id"), "--at")),
        },
    )


def register(groups: SubParsers) -> None:
    _register_approval(groups)
    _register_sod(groups)
    _register_sla(groups)
