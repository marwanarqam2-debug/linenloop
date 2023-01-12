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


def _ap_decide(db: Database, a: Args) -> Result:
    return approvals.decide(
        db, c.actor_from(a), a.code, a.decision, note=a.note, on_behalf_of=a.on_behalf_of
    ), 0


def _ap_withdraw(db: Database, a: Args) -> Result:
    return approvals.withdraw(db, c.actor_from(a), a.code, a.reason), 0


def _ap_show(db: Database, a: Args) -> Result:
    return approvals.get_request(db, a.code), 0


def _ap_list(db: Database, a: Args) -> Result:
    return approvals.list_requests(db, a.status, a.kind, a.requested_by, a.limit), 0


def _ap_inbox(db: Database, a: Args) -> Result:
    return inbox.inbox_for(db, a.person, a.as_of), 0


def _ap_expire(db: Database, a: Args) -> Result:
    result = approvals.expire_overdue(db, c.actor_from(a), a.as_of)
    return result, 1 if result["expired"] else 0


def _ap_ageing(db: Database, a: Args) -> Result:
    return inbox.ageing_report(db, a.as_of), 0


def _ap_workload(db: Database, a: Args) -> Result:
    return inbox.workload_by_approver(db), 0


def _ap_latency(db: Database, a: Args) -> Result:
    return inbox.decision_latency(db, a.kind), 0


def _ap_rates(db: Database, a: Args) -> Result:
    return inbox.approval_rates(db), 0


def _ap_bottlenecks(db: Database, a: Args) -> Result:
    return inbox.bottleneck_states(db, a.as_of), 0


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


def _sod_add(db: Database, a: Args) -> Result:
    return sod.add_sod_rule(
        db, c.actor_from(a), a.code, a.kind, a.action_a, a.action_b, a.severity
    ), 0


def _sod_rules(db: Database, a: Args) -> Result:
    return sod.list_sod_rules(db, a.kind, a.status, a.limit), 0


def _sod_retire(db: Database, a: Args) -> Result:
    return sod.retire_sod_rule(db, c.actor_from(a), a.code), 0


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


def _sla_clocks(db: Database, a: Args) -> Result:
    return sla.sla_clocks(db, a.as_of), 0


def _sla_escalate(db: Database, a: Args) -> Result:
    result = sla.run_escalations(db, c.actor_from(a), a.as_of)
    return result, 1 if result["created"] else 0


def _sla_events(db: Database, a: Args) -> Result:
    return sla.list_escalations(db, a.ref_kind, a.unacknowledged, a.limit), 0


def _sla_ack(db: Database, a: Args) -> Result:
    return sla.acknowledge_escalation(db, c.actor_from(a), a.event_id, a.at), 0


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
