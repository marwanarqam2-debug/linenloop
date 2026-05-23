"""Doctor checks for the clinic round.

Failures are broken invariants the domain enforces on write --
sites without the capacity their kind is measured in, units and
programmes crossing the compatibility matrices, pars promising a
unit more than it holds, packs issued after expiry or without a
synthetic reference, exchange headers disagreeing with their
lines, flagged returns without a quarantine case (or a case whose
quantity disagrees), quarantine releases by their flagger or with
turnaround and breach flags that do not reconcile, wearers and
visits attached to the wrong programme kind, completed visits
whose exchange does not service them, charge runs whose lines do
not sum to the header or whose approval and settlement were not
second-person, and compliance verdicts disagreeing with their
findings. Warnings are states an operator should clear: paused
sites, draft programmes, open quarantine, disputed exchanges and
unsettled charge runs.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "clinic_sites",
        "clinic_site_terms",
        "SELECT COUNT(*) AS n FROM clinic_sites"
        " WHERE site_kind NOT IN ('dental', 'vet', 'ambulance', 'care_home')"
        " OR decon_sla_hours < 1 OR decon_sla_hours > 720"
        " OR sterile_shelf_days < 1 OR sterile_shelf_days > 365"
        " OR (site_kind IN ('dental', 'vet') AND chairs < 1)"
        " OR (site_kind = 'ambulance' AND vehicles < 1)"
        " OR (site_kind = 'care_home' AND carers < 1)",
        "sites carry possible kinds, capacities and SLA terms",
        "{n} clinic site(s) with impossible terms",
    ),
    fail(
        "clinic_units",
        "clinic_unit_compatibility",
        "SELECT COUNT(*) AS n FROM clinic_units u"
        " JOIN clinic_sites s ON s.id = u.site_id"
        " WHERE u.capacity_pieces < 1"
        " OR (s.site_kind = 'dental'"
        "     AND u.unit_kind NOT IN ('chair', 'surgery', 'store'))"
        " OR (s.site_kind = 'vet'"
        "     AND u.unit_kind NOT IN ('surgery', 'consult_room', 'kennel', 'store'))"
        " OR (s.site_kind = 'ambulance'"
        "     AND u.unit_kind NOT IN ('vehicle', 'station_store'))"
        " OR (s.site_kind = 'care_home'"
        "     AND u.unit_kind NOT IN ('client_home', 'carer_round', 'store'))",
        "units belong to their site kind and hold a possible capacity",
        "{n} clinic unit(s) incompatible with their site",
    ),
    fail(
        "clinic_programmes",
        "clinic_programme_terms",
        "SELECT COUNT(*) AS n FROM clinic_programmes p"
        " JOIN clinic_sites s ON s.id = p.site_id"
        " WHERE p.per_piece_cents < 1 OR p.exchange_fee_cents < 0"
        " OR p.decon_fee_cents < 0 OR p.minimum_cents < 0"
        " OR (p.ends_on <> '' AND p.ends_on < p.starts_on)"
        " OR (s.site_kind = 'dental'"
        "     AND p.programme_kind NOT IN ('chair_linen', 'sterile_packs', 'uniforms'))"
        " OR (s.site_kind = 'vet'"
        "     AND p.programme_kind NOT IN ('surgery_linen', 'sterile_packs', 'uniforms'))"
        " OR (s.site_kind = 'ambulance' AND p.programme_kind NOT IN"
        "     ('vehicle_stock', 'blanket_exchange', 'sterile_packs', 'uniforms'))"
        " OR (s.site_kind = 'care_home'"
        "     AND p.programme_kind NOT IN ('home_packs', 'sterile_packs', 'uniforms'))"
        " OR (p.status = 'active' AND NOT EXISTS"
        "     (SELECT 1 FROM clinic_par_lines par WHERE par.programme_id = p.id))",
        "programmes price positively, fit their site, active ones carry pars",
        "{n} clinic programme(s) with impossible terms",
    ),
    fail(
        "clinic_par_lines",
        "clinic_par_capacity",
        "SELECT COUNT(*) AS n FROM ("
        " SELECT par.unit_id FROM clinic_par_lines par"
        " JOIN clinic_units u ON u.id = par.unit_id"
        " WHERE par.par_qty < 1 OR par.min_qty < 0 OR par.min_qty > par.par_qty"
        " GROUP BY par.unit_id"
        " HAVING SUM(par.par_qty) > MAX(u.capacity_pieces))",
        "par lines are possible and never over-promise a unit",
        "{n} clinic unit(s) promised more par than capacity",
    ),
    fail(
        "clinic_packs",
        "clinic_pack_lifecycle",
        "SELECT COUNT(*) AS n FROM clinic_packs pk"
        " JOIN clinic_programmes p ON p.id = pk.programme_id"
        " WHERE p.programme_kind <> 'sterile_packs'"
        " OR pk.expires_on <= pk.sterilised_on"
        " OR (pk.status IN ('issued', 'used', 'returned') AND (pk.issued_on = ''"
        "     OR pk.reference_code = '' OR pk.issued_on > pk.expires_on"
        "     OR pk.issued_on < pk.sterilised_on))",
        "packs sit on sterile programmes and issue inside shelf life",
        "{n} sterile pack(s) with impossible lifecycle",
    ),
    fail(
        "clinic_exchanges",
        "clinic_exchange_ledger",
        "SELECT COUNT(*) AS n FROM clinic_exchanges e"
        " WHERE e.delivered_qty < 0 OR e.collected_qty < 0 OR e.flagged_qty < 0"
        " OR e.flagged_qty > e.collected_qty"
        " OR e.variance_qty <> e.delivered_qty - e.collected_qty"
        " OR e.delivered_qty <> (SELECT COALESCE(SUM(delivered_qty), 0)"
        "     FROM clinic_exchange_lines WHERE exchange_id = e.id)"
        " OR e.collected_qty <> (SELECT COALESCE(SUM(collected_qty), 0)"
        "     FROM clinic_exchange_lines WHERE exchange_id = e.id)"
        " OR e.flagged_qty <> (SELECT COALESCE(SUM(flagged_qty), 0)"
        "     FROM clinic_exchange_lines WHERE exchange_id = e.id)"
        " OR (e.status = 'reconciled' AND (e.reconciled_by = ''"
        "     OR e.reconciled_on = ''"
        "     OR ((e.variance_qty <> 0 OR e.flagged_qty > 0)"
        "         AND LOWER(e.reconciled_by) = LOWER(e.created_by))))"
        " OR (e.status = 'disputed' AND e.dispute_reason = '')",
        "exchange headers reconcile lines, variance and reconciliation",
        "{n} clinic exchange(s) whose ledger does not reconcile",
    ),
    fail(
        "clinic_exchanges",
        "clinic_exchange_reference",
        "SELECT COUNT(*) AS n FROM clinic_exchanges e"
        " JOIN clinic_programmes p ON p.id = e.programme_id"
        " JOIN clinic_units u ON u.id = e.unit_id"
        " WHERE u.site_id <> p.site_id"
        " OR (e.exchange_kind = 'hospital_exchange'"
        "     AND (p.programme_kind <> 'blanket_exchange' OR e.reference_code = ''))"
        " OR (e.exchange_kind = 'visit_exchange'"
        "     AND (p.programme_kind <> 'home_packs' OR e.reference_code = ''))",
        "exchanges stay on their site and referenced kinds carry references",
        "{n} clinic exchange(s) crossing sites or missing references",
    ),
    fail(
        "clinic_quarantines",
        "clinic_quarantine_lifecycle",
        "SELECT COUNT(*) AS n FROM clinic_quarantines q"
        " JOIN clinic_exchanges e ON e.id = q.exchange_id"
        " WHERE q.qty < 1 OR q.qty <> e.flagged_qty OR q.due_at <= q.flagged_at"
        " OR (q.status IN ('cleared', 'destroyed') AND (q.cleared_by = ''"
        "     OR q.cleared_at = '' OR q.cleared_at < q.flagged_at"
        "     OR LOWER(q.cleared_by) = LOWER(q.created_by)"
        "     OR q.sla_breached <> (q.cleared_at > q.due_at)))"
        " OR (q.status = 'cleared' AND q.decon_started_at = '')",
        "quarantine cases match flagged loads and release second-person",
        "{n} quarantine case(s) with impossible lifecycle",
    ),
    fail(
        "clinic_exchanges",
        "clinic_flagged_quarantine",
        "SELECT COUNT(*) AS n FROM clinic_exchanges e"
        " WHERE e.flagged_qty > 0 AND NOT EXISTS"
        " (SELECT 1 FROM clinic_quarantines q WHERE q.exchange_id = e.id)",
        "every flagged return opened a quarantine case",
        "{n} flagged exchange(s) without a quarantine case",
    ),
    fail(
        "clinic_wearers",
        "clinic_wearer_terms",
        "SELECT COUNT(*) AS n FROM clinic_wearers w"
        " JOIN clinic_programmes p ON p.id = w.programme_id"
        " WHERE p.programme_kind <> 'uniforms' OR w.site_id <> p.site_id"
        " OR w.sets_issued < 1 OR w.cycle_days < 1 OR w.cycle_days > 90",
        "wearers sit on uniforms programmes with possible cycles",
        "{n} uniform wearer(s) with impossible terms",
    ),
    fail(
        "clinic_visits",
        "clinic_visit_link",
        "SELECT COUNT(*) AS n FROM clinic_visits vis"
        " JOIN clinic_programmes p ON p.id = vis.programme_id"
        " JOIN clinic_units u ON u.id = vis.unit_id"
        " LEFT JOIN clinic_exchanges e ON e.id = vis.exchange_id"
        " WHERE p.programme_kind <> 'home_packs' OR u.unit_kind <> 'client_home'"
        " OR u.site_id <> p.site_id"
        " OR (vis.status = 'completed' AND (e.id IS NULL"
        "     OR e.programme_id <> vis.programme_id OR e.unit_id <> vis.unit_id"
        "     OR e.exchange_kind <> 'visit_exchange'"
        "     OR substr(e.occurred_at, 1, 10) <> vis.visit_on))",
        "visits sit on home packs and completed ones link their exchange",
        "{n} care visit(s) with impossible linkage",
    ),
    fail(
        "clinic_charge_runs",
        "clinic_charge_arithmetic",
        "SELECT COUNT(*) AS n FROM clinic_charge_runs r"
        " WHERE r.period_end < r.period_start"
        " OR r.total_cents <> r.base_cents + r.surcharge_cents + r.tax_cents"
        " OR r.surcharge_bps < 0 OR r.surcharge_bps > 10000"
        " OR r.tax_bps < 0 OR r.tax_bps > 10000"
        " OR r.base_cents <> (SELECT COALESCE(SUM(base_cents), 0)"
        "     FROM clinic_charge_lines WHERE run_id = r.id)"
        " OR r.surcharge_cents <> (SELECT COALESCE(SUM(surcharge_cents), 0)"
        "     FROM clinic_charge_lines WHERE run_id = r.id)"
        " OR r.tax_cents <> (SELECT COALESCE(SUM(tax_cents), 0)"
        "     FROM clinic_charge_lines WHERE run_id = r.id)"
        " OR r.total_cents <> (SELECT COALESCE(SUM(total_cents), 0)"
        "     FROM clinic_charge_lines WHERE run_id = r.id)"
        " OR r.exchange_count <> (SELECT COALESCE(SUM(exchange_count), 0)"
        "     FROM clinic_charge_lines WHERE run_id = r.id)",
        "charge runs sum exactly from their apportioned lines",
        "{n} clinic charge run(s) whose arithmetic does not reconcile",
    ),
    fail(
        "clinic_charge_runs",
        "clinic_charge_approval",
        "SELECT COUNT(*) AS n FROM clinic_charge_runs r"
        " WHERE (r.status IN ('approved', 'settled') AND (r.approved_by = ''"
        "     OR r.approved_on = '' OR r.approved_on < r.period_end"
        "     OR LOWER(r.approved_by) = LOWER(r.created_by)))"
        " OR (r.status = 'settled' AND (r.settled_by = '' OR r.settled_on = ''"
        "     OR r.settlement_ref = '' OR r.settled_on < r.approved_on"
        "     OR LOWER(r.settled_by) IN (LOWER(r.approved_by), LOWER(r.created_by))))"
        " OR (r.status = 'void' AND r.void_reason = '')"
        " OR EXISTS (SELECT 1 FROM clinic_exchanges e"
        "     WHERE e.charge_run_id = r.id AND r.status = 'void')",
        "charge approval and settlement are second-person, void releases",
        "{n} clinic charge run(s) with impossible approval lifecycle",
    ),
    fail(
        "clinic_charge_lines",
        "clinic_charge_line_terms",
        "SELECT COUNT(*) AS n FROM clinic_charge_lines"
        " WHERE exchange_count < 1 OR piece_qty < 0 OR flagged_qty < 0"
        " OR base_cents < 0 OR surcharge_cents < 0 OR tax_cents < 0"
        " OR minimum_applied NOT IN (0, 1)"
        " OR total_cents <> base_cents + surcharge_cents + tax_cents",
        "charge lines carry possible quantities and exact totals",
        "{n} clinic charge line(s) with impossible terms",
    ),
    fail(
        "clinic_compliance_checks",
        "clinic_compliance_verdict",
        "SELECT COUNT(*) AS n FROM clinic_compliance_checks c"
        " WHERE c.scope NOT IN ('all', 'sterile', 'decon', 'par', 'uniforms')"
        " OR (c.verdict = 'pass') <> (c.finding_count = 0)"
        " OR c.finding_count <> (SELECT COUNT(*) FROM clinic_compliance_findings"
        "     WHERE check_id = c.id)"
        " OR c.expired_pack_count < 0 OR c.overdue_quarantine_count < 0"
        " OR c.par_shortfall_count < 0 OR c.due_wearer_count < 0",
        "compliance verdicts and counts reconcile their findings",
        "{n} clinic compliance check(s) whose verdict does not reconcile",
    ),
    warn(
        "clinic_sites",
        "clinic_sites_paused",
        "SELECT COUNT(*) AS n FROM clinic_sites WHERE status = 'paused'",
        "no clinic sites paused",
        "{n} clinic site(s) paused",
    ),
    warn(
        "clinic_programmes",
        "clinic_programmes_draft",
        "SELECT COUNT(*) AS n FROM clinic_programmes WHERE status = 'draft'",
        "no clinic programmes left in draft",
        "{n} clinic programme(s) left in draft",
    ),
    warn(
        "clinic_quarantines",
        "clinic_quarantines_open",
        "SELECT COUNT(*) AS n FROM clinic_quarantines WHERE status IN ('quarantined', 'decon')",
        "no quarantine cases open",
        "{n} quarantine case(s) open",
    ),
    warn(
        "clinic_exchanges",
        "clinic_exchanges_disputed",
        "SELECT COUNT(*) AS n FROM clinic_exchanges WHERE status = 'disputed'",
        "no clinic exchanges disputed",
        "{n} clinic exchange(s) disputed",
    ),
    warn(
        "clinic_charge_runs",
        "clinic_charges_unsettled",
        "SELECT COUNT(*) AS n FROM clinic_charge_runs WHERE status IN ('draft', 'approved')",
        "no clinic charge runs unsettled",
        "{n} clinic charge run(s) unsettled",
    ),
)


def clinic_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
