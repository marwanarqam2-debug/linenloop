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
                c.spec("code! customer-code! name! email! role! site on"),
            ),
            "account-list": (
                "portal accounts",
                call(ac.list_accounts, "customer_code", "status", "role", "limit"),
                c.spec("customer-code status role @limit"),
            ),
            "account-show": (
                "one portal account with its site grants",
                call(ac.get_account, "code"),
                c.spec("=code"),
            ),
            "account-status": (
                "move a portal account to a status",
                call(ac.set_account_status, "code", "status", actor=True, kw={"on": "on"}),
                c.spec("=code status! on"),
            ),
            "grant-add": (
                "grant an account access to one site",
                call(ac.grant_site, "account", "site", "access", actor=True),
                c.spec("account! site! access!"),
            ),
            "grant-revoke": (
                "revoke an account's site grant",
                call(ac.revoke_site, "account", "site", "on", actor=True),
                c.spec("account! site! on!"),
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
                c.spec(
                    "code! customer-code! weekdays! window-start! window-end! cutoff!",
                    "lead-days:int! min-total:int! max-total:int! min-line:int!",
                    "max-line:int! effective-from! site contract pack:int=1",
                    "effective-to",
                ),
            ),
            "rule-list": (
                "ordering rules",
                call(ru.list_rules, "customer_code", "status", "limit"),
                c.spec("customer-code status @limit"),
            ),
            "rule-show": (
                "one ordering rule with its item lines",
                call(ru.get_rule, "code"),
                c.spec("=code"),
            ),
            "rule-retire": (
                "retire an ordering rule",
                call(ru.retire_rule, "code", actor=True),
                c.spec("=code"),
            ),
            "rule-line-set": (
                "set one item's bounds inside a rule",
                _rule_line,
                c.spec("rule! item! min-qty:int! max-qty:int! pack:int=1 par:int=-1"),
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
                c.spec("code! account! contract! item! on-hand:int! counted-on!"),
            ),
            "suggest": (
                "par-based suggested order (exit 1 outside total bounds)",
                _suggest,
                c.spec("account! contract! placed-at!"),
            ),
            "order-create": (
                "place a draft self-service order (lines ITEM=qty,...)",
                _create_order,
                c.spec("code! account! contract! placed-at! delivery-on! lines!"),
            ),
            "order-list": (
                "portal orders",
                call(od.list_orders, "customer_code", "account", "status", "limit"),
                c.spec("customer-code account status @limit"),
            ),
            "order-show": (
                "one portal order with lines and approval steps",
                call(od.get_order, "code"),
                c.spec("=code"),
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
                c.spec("=code account! reason! on!"),
            ),
        },
    )
    register_ops(group)
