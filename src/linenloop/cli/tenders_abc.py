"""Variation and ABC command groups beside ``tender``.

``variation`` (contract variation orders) and ``abc``
(activity-based costing). Registrations are tables; every rule
lives in the domain modules.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import abc_costing, abc_reports, contract_variation_apply, contract_variations
from linenloop.cli import common as c
from linenloop.money import parse_cents

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted


def _money(value: str | None, field: str) -> int:
    return parse_cents(value, field) if value else 0


def register_variations(groups: SubParsers) -> None:
    group = c.add_group(groups, "variation", "contract variation orders")
    var = contract_variations
    c.leaves(
        group,
        (
            "add",
            "create a variation order",
            lambda db, a: (
                var.create_variation(
                    db,
                    c.actor_from(a),
                    a.code,
                    a.contract,
                    a.title,
                    a.effective_from,
                    a.kind,
                    a.description,
                    _money(a.monthly_delta, "monthly delta"),
                    _money(a.one_off, "one-off"),
                    _money(a.new_minimum, "new minimum") if a.new_minimum else None,
                    a.new_ends,
                ),
                0,
            ),
            (
                req("--code"),
                req("--contract"),
                req("--title"),
                req("--effective-from"),
                dft("--kind", "mixed"),
                dft("--description", ""),
                "--monthly-delta",
                "--one-off",
                "--new-minimum",
                "--new-ends",
            ),
        ),
        ("show", "show one variation", lambda db, a: (var.get_variation(db, a.code), 0), ("code",)),
        (
            "list",
            "list variations",
            lambda db, a: (var.list_variations(db, a.contract, a.status, a.limit), 0),
            ("--contract", "--status", c.LIMIT_ARG),
        ),
        (
            "line",
            "add a par/price variation line",
            lambda db, a: (
                var.add_variation_line(
                    db,
                    c.actor_from(a),
                    a.code,
                    a.item,
                    a.new_par,
                    _money(a.new_rental, "new rental") if a.new_rental else None,
                ),
                0,
            ),
            ("code", req("--item"), int_arg("--new-par"), "--new-rental"),
        ),
        (
            "line-remove",
            "remove a variation line",
            lambda db, a: (var.remove_variation_line(db, c.actor_from(a), a.code, a.item), 0),
            ("code", req("--item")),
        ),
        (
            "lines",
            "list variation lines",
            lambda db, a: (var.list_variation_lines(db, a.code), 0),
            ("code",),
        ),
        (
            "preview",
            "knock-on preview before approval",
            lambda db, a: (var.variation_preview(db, a.code), 0),
            ("code",),
        ),
        (
            "submit",
            "submit a variation for approval",
            lambda db, a: (var.set_variation_status(db, c.actor_from(a), a.code, "pending"), 0),
            ("code",),
        ),
        (
            "approve",
            "approve a variation (second person)",
            lambda db, a: (var.set_variation_status(db, c.actor_from(a), a.code, "approved"), 0),
            ("code",),
        ),
        (
            "reject",
            "reject a variation",
            lambda db, a: (var.set_variation_status(db, c.actor_from(a), a.code, "rejected"), 0),
            ("code",),
        ),
        (
            "cancel",
            "cancel a variation",
            lambda db, a: (var.set_variation_status(db, c.actor_from(a), a.code, "cancelled"), 0),
            ("code",),
        ),
        (
            "apply",
            "apply an approved variation",
            lambda db, a: (
                contract_variation_apply.apply_variation(db, c.actor_from(a), a.code, a.as_of),
                0,
            ),
            ("code", "--as-of"),
        ),
        (
            "due",
            "approved variations due to apply (exit 1 when any)",
            lambda db, a: c.negative(contract_variation_apply.due_variations(db, a.as_of)),
            ("--as-of",),
        ),
        (
            "summary",
            "variation pipeline by status",
            lambda db, a: (contract_variation_apply.variation_summary(db), 0),
            (),
        ),
        (
            "history",
            "variation totals for a contract",
            lambda db, a: (contract_variation_apply.variation_history(db, a.contract), 0),
            (req("--contract"),),
        ),
    )


def register_abc(groups: SubParsers) -> None:
    group = c.add_group(groups, "abc", "activity-based costing pools and profitability")
    c.leaves(
        group,
        (
            "pool-add",
            "create a cost pool",
            lambda db, a: (
                abc_costing.create_cost_pool(
                    db,
                    c.actor_from(a),
                    a.code,
                    a.name,
                    a.driver,
                    a.period_start,
                    a.period_end,
                    _money(a.total, "pool total"),
                ),
                0,
            ),
            (req("--code"), req("--name"), req("--driver"), *c.PERIOD_ARGS, req("--total")),
        ),
        (
            "pool-show",
            "show one cost pool",
            lambda db, a: (abc_costing.get_cost_pool(db, a.code), 0),
            ("code",),
        ),
        (
            "pools",
            "list cost pools",
            lambda db, a: (abc_costing.list_cost_pools(db, a.status, a.limit), 0),
            ("--status", c.LIMIT_ARG),
        ),
        (
            "driver-set",
            "record a driver quantity for a customer or contract",
            lambda db, a: (
                abc_costing.set_driver_quantity(
                    db, c.actor_from(a), a.code, a.subject_kind, a.subject, a.quantity
                ),
                0,
            ),
            ("code", req("--subject-kind"), req("--subject"), int_arg("--quantity")),
        ),
        (
            "drivers",
            "list driver quantities",
            lambda db, a: (abc_costing.list_driver_quantities(db, a.code), 0),
            ("code",),
        ),
        (
            "drivers-copy",
            "copy driver quantities from another pool",
            lambda db, a: (
                abc_costing.copy_driver_quantities(db, c.actor_from(a), a.from_pool, a.code),
                0,
            ),
            ("code", req("--from-pool")),
        ),
        (
            "derive",
            "derive driver quantities from operations data",
            lambda db, a: (abc_costing.derive_driver_quantities(db, c.actor_from(a), a.code), 0),
            ("code",),
        ),
        (
            "allocate",
            "allocate a pool exactly across drivers",
            lambda db, a: (abc_costing.allocate_pool(db, c.actor_from(a), a.code), 0),
            ("code",),
        ),
        (
            "allocations",
            "list pool allocations",
            lambda db, a: (abc_costing.list_allocations(db, a.code), 0),
            ("code",),
        ),
        (
            "pool-close",
            "close an allocated pool",
            lambda db, a: (abc_costing.close_cost_pool(db, c.actor_from(a), a.code), 0),
            ("code",),
        ),
        (
            "reconcile",
            "pool reconciliation (exit 1 when it does not foot)",
            lambda db, a: (
                (row := abc_costing.pool_reconciliation(db, a.code)),
                0 if row["reconciled"] else 1,
            ),
            ("code",),
        ),
        (
            "profitability",
            "ABC vs simple profitability per customer",
            lambda db, a: (abc_reports.abc_profitability(db, a.period_start, a.period_end), 0),
            c.PERIOD_ARGS,
        ),
        (
            "reconciliation",
            "all pools in a period (exit 1 when unreconciled)",
            lambda db, a: (
                (row := abc_reports.abc_reconciliation(db, a.period_start, a.period_end)),
                0 if row["all_reconciled"] else 1,
            ),
            c.PERIOD_ARGS,
        ),
        (
            "summary",
            "headline ABC position for a period",
            lambda db, a: (abc_reports.abc_summary(db, a.period_start, a.period_end), 0),
            c.PERIOD_ARGS,
        ),
        (
            "contracts",
            "allocated cost per contract",
            lambda db, a: (
                abc_reports.contract_abc_profitability(db, a.period_start, a.period_end),
                0,
            ),
            c.PERIOD_ARGS,
        ),
    )
