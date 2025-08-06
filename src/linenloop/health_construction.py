"""Doctor checks for the construction and trades round.

Failures are broken invariants the domain enforces on write -- an
issue returned beyond its quantity or whose charge is not the sum
of its components, a hire total that is not days-times-rate plus
damage and loss, a settled hire whose deposit split does not
reconcile, a batch accepted beyond what returned, a settled batch
whose deduction, retention and net do not sum to gross, a welfare
service total that is not consumables plus service, an allocated
site charge whose crew lines or shares do not sum exactly, and any
settlement performed by its own creator. Warnings are states an
operator should clear: overdue exchanges, hire past due, welfare
services overdue, work awaiting settlement, draft sites and
charges never allocated.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "construction_sites",
        "construction_site_bounds",
        "SELECT COUNT(*) AS n FROM construction_sites"
        " WHERE exchange_cadence_days <= 0"
        " OR (ends_on <> '' AND ends_on < starts_on)",
        "site cadences are positive and windows ordered",
        "{n} construction site(s) with impossible bounds",
    ),
    fail(
        "construction_garment_issues",
        "construction_issue_quantities",
        "SELECT COUNT(*) AS n FROM construction_garment_issues"
        " WHERE quantity <= 0 OR returned_quantity < 0 OR lost_quantity < 0"
        " OR returned_quantity + lost_quantity > quantity"
        " OR due_on < issued_on",
        "issue quantities never exceed what was issued",
        "{n} garment issue(s) with impossible quantities",
    ),
    fail(
        "construction_garment_issues",
        "construction_issue_charges",
        "SELECT COUNT(*) AS n FROM construction_garment_issues"
        " WHERE charge_cents <> base_cents + surcharge_cents"
        "  + lost_cents + late_cents"
        " OR lost_cents <> lost_quantity * replacement_cents"
        " OR base_cents <> returned_quantity * unit_charge_cents",
        "issue charges are the sum of their named components",
        "{n} garment issue(s) whose charge does not reconcile",
    ),
    fail(
        "construction_ppe_checks",
        "construction_ppe_windows",
        "SELECT COUNT(*) AS n FROM construction_ppe_checks WHERE expires_on <= checked_on",
        "PPE checks expire after they are checked",
        "{n} PPE check(s) with an impossible window",
    ),
    fail(
        "construction_hire_contracts",
        "construction_hire_totals",
        "SELECT COUNT(*) AS n FROM construction_hire_contracts"
        " WHERE status IN ('returned', 'settled') AND ("
        " hire_cents <> hire_days * daily_rate_cents"
        " OR total_cents <> hire_cents + damage_cents + loss_cents"
        " OR hire_days <= 0)",
        "hire totals are days times rate plus damage and loss",
        "{n} hire contract(s) whose total does not reconcile",
    ),
    fail(
        "construction_hire_contracts",
        "construction_hire_deposit_split",
        "SELECT COUNT(*) AS n FROM construction_hire_contracts"
        " WHERE status = 'settled' AND ("
        " deposit_applied_cents + balance_due_cents <> total_cents"
        " OR deposit_applied_cents + deposit_refund_cents <> deposit_cents"
        " OR settled_by = '' OR settled_by = created_by)",
        "settled hire deposit splits reconcile under segregation of duties",
        "{n} settled hire contract(s) whose deposit split does not reconcile",
    ),
    fail(
        "construction_hire_items",
        "construction_hire_item_state",
        "SELECT COUNT(*) AS n FROM construction_hire_items h"
        " WHERE (h.status = 'on_hire' AND NOT EXISTS ("
        "  SELECT 1 FROM construction_hire_contracts c"
        "  WHERE c.hire_item_id = h.id AND c.status = 'on_hire'))"
        " OR (h.status = 'available' AND EXISTS ("
        "  SELECT 1 FROM construction_hire_contracts c"
        "  WHERE c.hire_item_id = h.id"
        "  AND c.status IN ('reserved', 'on_hire')))",
        "hire item state matches its live contract",
        "{n} hire item(s) whose state disagrees with their contract",
    ),
    fail(
        "construction_sub_batches",
        "construction_batch_quantities",
        "SELECT COUNT(*) AS n FROM construction_sub_batches"
        " WHERE pieces <= 0 OR returned_pieces > pieces"
        " OR rejected_pieces > returned_pieces"
        " OR accepted_pieces <> returned_pieces - rejected_pieces",
        "batch quantities reconcile sent, returned and accepted",
        "{n} subcontract batch(es) with impossible quantities",
    ),
    fail(
        "construction_sub_batches",
        "construction_batch_settlement",
        "SELECT COUNT(*) AS n FROM construction_sub_batches"
        " WHERE status = 'settled' AND ("
        " gross_cents <> accepted_pieces * rate_cents_per_piece"
        " OR deduction_cents + retention_cents + net_cents <> gross_cents"
        " OR settled_by = '' OR settled_by = created_by)",
        "settled batch splits reconcile under segregation of duties",
        "{n} settled batch(es) whose split does not reconcile",
    ),
    fail(
        "construction_sub_checks",
        "construction_check_samples",
        "SELECT COUNT(*) AS n FROM construction_sub_checks"
        " WHERE sample_pieces <= 0 OR defects < 0 OR defects > sample_pieces",
        "quality samples bound their defects",
        "{n} quality check(s) with impossible samples",
    ),
    fail(
        "construction_welfare_services",
        "construction_service_totals",
        "SELECT COUNT(*) AS n FROM construction_welfare_services"
        " WHERE total_cents <> consumables_cents + service_cents",
        "welfare service totals are consumables plus service",
        "{n} welfare service(s) with inexact totals",
    ),
    fail(
        "construction_site_charges",
        "construction_charge_allocation",
        "SELECT COUNT(*) AS n FROM construction_site_charges ch"
        " WHERE ch.status = 'allocated' AND ("
        " ch.allocated_cents <> ch.total_cents"
        " OR ch.allocated_by = '' OR ch.allocated_by = ch.created_by"
        " OR ch.total_cents <> COALESCE((SELECT SUM(amount_cents)"
        "  FROM construction_cost_allocations a WHERE a.charge_id = ch.id), 0)"
        " OR 10000 <> COALESCE((SELECT SUM(share_bps)"
        "  FROM construction_cost_allocations a WHERE a.charge_id = ch.id), 0))",
        "allocated site charges sum exactly across crews and shares",
        "{n} site charge(s) whose allocation does not reconcile",
    ),
    warn(
        "construction_garment_issues",
        "construction_exchanges_overdue",
        "SELECT COUNT(*) AS n FROM construction_garment_issues"
        " WHERE status IN ('issued', 'partial') AND due_on < date('now')",
        "no garment exchanges overdue",
        "{n} garment exchange(s) overdue",
    ),
    warn(
        "construction_hire_contracts",
        "construction_hire_overdue",
        "SELECT COUNT(*) AS n FROM construction_hire_contracts"
        " WHERE status = 'on_hire' AND due_on < date('now')",
        "no hire contracts past their due date",
        "{n} hire contract(s) past due",
    ),
    warn(
        "construction_hire_contracts",
        "construction_hire_unsettled",
        "SELECT COUNT(*) AS n FROM construction_hire_contracts WHERE status = 'returned'",
        "no returned hire awaiting settlement",
        "{n} returned hire contract(s) awaiting settlement",
    ),
    warn(
        "construction_sub_batches",
        "construction_batches_unsettled",
        "SELECT COUNT(*) AS n FROM construction_sub_batches WHERE status = 'checked'",
        "no checked batches awaiting settlement",
        "{n} checked batch(es) awaiting settlement",
    ),
    warn(
        "construction_welfare_units",
        "construction_welfare_overdue",
        "SELECT COUNT(*) AS n FROM construction_welfare_units"
        " WHERE status = 'active' AND next_service_on < date('now')",
        "no welfare units overdue for service",
        "{n} welfare unit(s) overdue for service",
    ),
    warn(
        "construction_sites",
        "construction_sites_draft",
        "SELECT COUNT(*) AS n FROM construction_sites WHERE status = 'draft'",
        "no construction sites left in draft",
        "{n} construction site(s) left in draft",
    ),
    warn(
        "construction_site_charges",
        "construction_charges_draft",
        "SELECT COUNT(*) AS n FROM construction_site_charges WHERE status = 'draft'",
        "no site charges left unallocated",
        "{n} site charge(s) left unallocated",
    ),
)


def construction_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
