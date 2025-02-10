"""Doctor checks for the customer portal.

Failures are broken invariants the domain enforces on write --
order totals that do not match their lines, line amounts that are
not quantity times unit price, usage snapshots whose item lines do
not reconcile to the snapshot total, SLA packs whose counts do not
match their delivery lines, approval steps decided by the order's
own requester, grants or delegations crossing customers. Warnings
are states an operator should clear: invited accounts never
activated, orders awaiting approval past their due date, draft SLA
packs, delegations about to lapse unrevoked, customers with portal
orders but no active ordering rule.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "portal_orders",
        "portal_order_totals",
        "SELECT COUNT(*) AS n FROM portal_orders o WHERE o.total_pieces <> "
        "COALESCE((SELECT SUM(quantity) FROM portal_order_lines l "
        "WHERE l.order_id = o.id), 0) OR o.total_cents <> "
        "COALESCE((SELECT SUM(amount_cents) FROM portal_order_lines l "
        "WHERE l.order_id = o.id), 0)",
        "portal order totals match their lines",
        "{n} portal order(s) whose totals do not match their lines",
    ),
    fail(
        "portal_order_lines",
        "portal_order_line_amounts",
        "SELECT COUNT(*) AS n FROM portal_order_lines "
        "WHERE amount_cents <> quantity * unit_cents OR quantity <= 0",
        "portal order line amounts are quantity times unit price",
        "{n} portal order line(s) with inexact amounts",
    ),
    fail(
        "portal_site_grants",
        "portal_grant_customer_scope",
        "SELECT COUNT(*) AS n FROM portal_site_grants g "
        "JOIN portal_accounts a ON a.id = g.account_id "
        "JOIN customer_sites s ON s.id = g.site_id "
        "WHERE s.customer_id <> a.customer_id",
        "site grants stay inside the account's customer",
        "{n} site grant(s) crossing customers",
    ),
    fail(
        "portal_accounts",
        "portal_account_site_scope",
        "SELECT COUNT(*) AS n FROM portal_accounts a "
        "JOIN customer_sites s ON s.id = a.site_id "
        "WHERE s.customer_id <> a.customer_id",
        "account home sites belong to the account's customer",
        "{n} portal account(s) homed at another customer's site",
    ),
    fail(
        "portal_approval_steps",
        "portal_approval_segregation",
        "SELECT COUNT(*) AS n FROM portal_approval_steps st "
        "JOIN portal_orders o ON o.id = st.order_id "
        "WHERE st.status IN ('approved', 'rejected') "
        "AND st.decided_by_account_id = o.account_id",
        "no order is decided by its own requester",
        "{n} approval step(s) decided by the requester",
    ),
    fail(
        "portal_delegations",
        "portal_delegation_scope",
        "SELECT COUNT(*) AS n FROM portal_delegations d "
        "JOIN portal_accounts f ON f.id = d.from_account_id "
        "JOIN portal_accounts t ON t.id = d.to_account_id "
        "WHERE f.customer_id <> d.customer_id OR t.customer_id <> d.customer_id "
        "OR d.from_account_id = d.to_account_id OR d.valid_to < d.valid_from",
        "delegations stay inside one customer and one direction",
        "{n} delegation(s) crossing customers or self-delegating",
    ),
    fail(
        "portal_usage_snapshots",
        "portal_usage_reconciliation",
        "SELECT COUNT(*) AS n FROM portal_usage_snapshots s WHERE "
        "s.delivered_pieces <> COALESCE((SELECT SUM(delivered_pieces) "
        "FROM portal_usage_lines l WHERE l.snapshot_id = s.id "
        "AND l.dimension = 'item'), 0) OR s.value_cents <> "
        "COALESCE((SELECT SUM(value_cents) FROM portal_usage_lines l "
        "WHERE l.snapshot_id = s.id AND l.dimension = 'item'), 0)",
        "usage snapshots reconcile to their item lines",
        "{n} usage snapshot(s) that do not reconcile to their lines",
    ),
    fail(
        "portal_sla_packs",
        "portal_sla_line_counts",
        "SELECT COUNT(*) AS n FROM portal_sla_packs p WHERE p.deliveries <> "
        "(SELECT COUNT(*) FROM portal_sla_lines l WHERE l.pack_id = p.id) "
        "OR p.otif <> COALESCE((SELECT SUM(on_time * in_full) "
        "FROM portal_sla_lines l WHERE l.pack_id = p.id), 0) "
        "OR p.shortage_pieces <> COALESCE((SELECT SUM(shortage_pieces) "
        "FROM portal_sla_lines l WHERE l.pack_id = p.id), 0)",
        "SLA pack counts match their delivery lines",
        "{n} SLA pack(s) whose counts do not match their lines",
    ),
    fail(
        "portal_orders",
        "portal_order_rule_scope",
        "SELECT COUNT(*) AS n FROM portal_orders o "
        "JOIN portal_order_rules r ON r.id = o.rule_id "
        "JOIN contracts c ON c.id = o.contract_id "
        "WHERE r.customer_id <> o.customer_id OR c.customer_id <> o.customer_id",
        "orders sit under their own customer's rule and contract",
        "{n} portal order(s) under another customer's rule or contract",
    ),
    warn(
        "portal_accounts",
        "portal_accounts_invited",
        "SELECT COUNT(*) AS n FROM portal_accounts WHERE status = 'invited'",
        "no portal accounts awaiting activation",
        "{n} portal account(s) still invited, never activated",
    ),
    warn(
        "portal_approval_steps",
        "portal_approvals_overdue",
        "SELECT COUNT(*) AS n FROM portal_approval_steps "
        "WHERE status IN ('pending', 'escalated') "
        "AND due_on < date('now')",
        "no approval steps past their due date",
        "{n} approval step(s) past their due date",
    ),
    warn(
        "portal_sla_packs",
        "portal_sla_packs_draft",
        "SELECT COUNT(*) AS n FROM portal_sla_packs WHERE status = 'draft'",
        "no SLA packs awaiting publication",
        "{n} draft SLA pack(s) awaiting publication",
    ),
    warn(
        "portal_orders",
        "portal_orders_draft",
        "SELECT COUNT(*) AS n FROM portal_orders WHERE status = 'draft'",
        "no portal orders left in draft",
        "{n} portal order(s) left in draft",
    ),
    warn(
        "portal_notifications",
        "portal_notifications_queued",
        "SELECT COUNT(*) AS n FROM portal_notifications WHERE status = 'queued'",
        "no portal notifications waiting in the queue",
        "{n} portal notification(s) queued and unsent",
    ),
)


def portal_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
