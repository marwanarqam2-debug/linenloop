"""Clinic tables. Composed into the snapshot spec (export v67).

Parents before children so import satisfies foreign keys: sites,
units and programmes with their par lines, sterile packs, charge
runs before the exchanges that claim them, exchange lines,
quarantine cases, wearers, visits, charge lines, then compliance
checks with their findings. Every column travels -- synthetic
references, decon deadlines and settlement references are the
operational record, and there are no credentials or real patient
or client identifiers in this round to exclude.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "clinic_sites": column_tuple(
        "id code name site_kind customer_code chairs vehicles carers "
        "decon_sla_hours sterile_shelf_days status created_by created_at"
    ),
    "clinic_units": column_tuple(
        "id code site_id unit_kind ref_code capacity_pieces status created_by created_at"
    ),
    "clinic_programmes": column_tuple(
        "id code site_id programme_kind name starts_on ends_on per_piece_cents "
        "exchange_fee_cents decon_fee_cents minimum_cents status created_by created_at"
    ),
    "clinic_par_lines": column_tuple("id programme_id unit_id item_kind par_qty min_qty"),
    "clinic_packs": column_tuple(
        "id code programme_id unit_id pack_kind sterilised_on expires_on status "
        "issued_on reference_code created_by created_at"
    ),
    "clinic_charge_runs": column_tuple(
        "id code site_id period_start period_end status exchange_count piece_qty "
        "flagged_qty base_cents surcharge_bps surcharge_cents tax_bps tax_cents "
        "total_cents approved_by approved_on settled_by settled_on settlement_ref "
        "void_reason created_by created_at"
    ),
    "clinic_exchanges": column_tuple(
        "id code programme_id unit_id exchange_kind occurred_at reference_code "
        "delivered_qty collected_qty flagged_qty variance_qty status charge_run_id "
        "reconciled_by reconciled_on dispute_reason created_by created_at"
    ),
    "clinic_exchange_lines": column_tuple(
        "id exchange_id item_kind delivered_qty collected_qty flagged_qty"
    ),
    "clinic_quarantines": column_tuple(
        "id code exchange_id programme_id qty reason status flagged_at due_at "
        "decon_started_at cleared_by cleared_at turnaround_hours sla_breached "
        "created_by created_at"
    ),
    "clinic_wearers": column_tuple(
        "id code site_id programme_id wearer_code role size_code sets_issued "
        "cycle_days last_exchange_on status created_by created_at"
    ),
    "clinic_visits": column_tuple(
        "id code programme_id unit_id visit_on carer_code status exchange_id created_by created_at"
    ),
    "clinic_charge_lines": column_tuple(
        "id run_id programme_id exchange_count piece_qty flagged_qty base_cents "
        "minimum_applied surcharge_cents tax_cents total_cents"
    ),
    "clinic_compliance_checks": column_tuple(
        "id code site_id scope checked_at verdict finding_count expired_pack_count "
        "overdue_quarantine_count par_shortfall_count due_wearer_count "
        "created_by created_at"
    ),
    "clinic_compliance_findings": column_tuple("id check_id finding_kind ref_code severity detail"),
}
