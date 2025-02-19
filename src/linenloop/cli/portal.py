"""Portal command group: accounts, grants, rules, orders.

Placement moments are explicit flags (``--placed-at``) because
window and cut-off decisions must replay exactly; nothing reads
the clock. Exit 1 is the negative answer: a suggestion outside the
rule's total bounds, an overview with gaps, an SLA pack missing
its target. Account codes are attribution, not authentication --
see the portal guide.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import portal_accounts, portal_orders, portal_rules, portal_suggest
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.cli.portal_ops import register_ops
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg = c.required, c.integer
LIMIT = c.LIMIT_ARG
call = c.call_handler
ac, ru, od, sg = portal_accounts, portal_rules, portal_orders, portal_suggest


def _create_order(db: Database, a: Args) -> Result:
    result = od.create_order(
        db,
        c.actor_from(a),
        a.code,
        a.account,
        a.contract,
        a.placed_at,
        a.delivery_on,
        c.parse_quantities(a.lines, "lines"),
    )
    return result, 0


def _rule_line(db: Database, a: Args) -> Result:
    result = ru.set_rule_line(
        db,
        c.actor_from(a),
        a.rule,
        a.item,
        a.min_qty,
        a.max_qty,
        a.pack,
        a.par if a.par >= 0 else None,
    )
    return result, 0


def _suggest(db: Database, a: Args) -> Result:
    result = sg.suggest_order(db, a.account, a.contract, a.placed_at)
    return result, 0 if result["within_total_bounds"] else 1


def register(groups: SubParsers) -> None:
    group = c.add_group(
        groups,
        "portal",
        "customer portal: accounts, ordering rules, orders, approvals, usage, SLA",
    )
    c.register_table(
        group,
        {
            "account-add": (
                "invite a portal account for a customer",
                call(
                    ac.add_account,
                    "code",
                    "customer_code",
                    "name",
                    "email",
                    "role",
                    actor=True,
                    kw={"site_code": "site", "on": "on"},
                ),
                (
                    req("--code"),
                    req("--customer-code"),
                    req("--name"),
                    req("--email"),
                    req("--role"),
                    "--site",
                    "--on",
                ),
            ),
            "account-list": (
                "portal accounts",
                call(ac.list_accounts, "customer_code", "status", "role", "limit"),
                ("--customer-code", "--status", "--role", LIMIT),
            ),
            "account-show": (
                "one portal account with its site grants",
                call(ac.get_account, "code"),
                ("code",),
            ),
            "account-status": (
                "move a portal account to a status",
                call(ac.set_account_status, "code", "status", actor=True, kw={"on": "on"}),
                ("code", req("--status"), "--on"),
            ),
            "grant-add": (
                "grant an account access to one site",
                call(ac.grant_site, "account", "site", "access", actor=True),
                (req("--account"), req("--site"), req("--access")),
            ),
            "grant-revoke": (
                "revoke an account's site grant",
                call(ac.revoke_site, "account", "site", "on", actor=True),
                (req("--account"), req("--site"), req("--on")),
            ),
            "rule-add": (
                "set a self-service ordering rule",
                call(
                    ru.add_rule,
                    "code",
                    "customer_code",
                    "weekdays",
                    "window_start",
                    "window_end",
                    "cutoff",
                    "lead_days",
                    "min_total",
                    "max_total",
                    "min_line",
                    "max_line",
                    "effective_from",
                    actor=True,
                    kw={
                        "site_code": "site",
                        "contract_code": "contract",
                        "pack_multiple": "pack",
                        "effective_to": "effective_to",
                    },
                ),
                (
                    req("--code"),
                    req("--customer-code"),
                    req("--weekdays"),
                    req("--window-start"),
                    req("--window-end"),
                    req("--cutoff"),
                    int_arg("--lead-days"),
                    int_arg("--min-total"),
                    int_arg("--max-total"),
                    int_arg("--min-line"),
                    int_arg("--max-line"),
                    req("--effective-from"),
                    "--site",
                    "--contract",
                    int_arg("--pack", 1),
                    "--effective-to",
                ),
            ),
            "rule-list": (
                "ordering rules",
                call(ru.list_rules, "customer_code", "status", "limit"),
                ("--customer-code", "--status", LIMIT),
            ),
            "rule-show": (
                "one ordering rule with its item lines",
                call(ru.get_rule, "code"),
                ("code",),
            ),
            "rule-retire": (
                "retire an ordering rule",
                call(ru.retire_rule, "code", actor=True),
                ("code",),
            ),
            "rule-line-set": (
                "set one item's bounds inside a rule",
                _rule_line,
                (
                    req("--rule"),
                    req("--item"),
                    int_arg("--min-qty"),
                    int_arg("--max-qty"),
                    int_arg("--pack", 1),
                    int_arg("--par", -1),
                ),
            ),
            "stock-count": (
                "record an on-hand count for par suggestions",
                call(
                    sg.record_stock_count,
                    "code",
                    "account",
                    "contract",
                    "item",
                    "on_hand",
                    "counted_on",
                    actor=True,
                ),
                (
                    req("--code"),
                    req("--account"),
                    req("--contract"),
                    req("--item"),
                    int_arg("--on-hand"),
                    req("--counted-on"),
                ),
            ),
            "suggest": (
                "par-based suggested order (exit 1 outside total bounds)",
                _suggest,
                (req("--account"), req("--contract"), req("--placed-at")),
            ),
            "order-create": (
                "place a draft self-service order (lines ITEM=qty,...)",
                _create_order,
                (
                    req("--code"),
                    req("--account"),
                    req("--contract"),
                    req("--placed-at"),
                    req("--delivery-on"),
                    req("--lines"),
                ),
            ),
            "order-list": (
                "portal orders",
                call(od.list_orders, "customer_code", "account", "status", "limit"),
                ("--customer-code", "--account", "--status", LIMIT),
            ),
            "order-show": (
                "one portal order with lines and approval steps",
                call(od.get_order, "code"),
                ("code",),
            ),
            "order-cancel": (
                "cancel a draft or pending order",
                call(
                    od.cancel_order,
                    "code",
                    "account",
                    "reason",
                    "on",
                    actor=True,
                ),
                ("code", req("--account"), req("--reason"), req("--on")),
            ),
        },
    )
    register_ops(group)
