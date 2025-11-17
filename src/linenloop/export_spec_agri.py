"""Agri tables. Composed into the snapshot spec (export v58).

Parents before children so import satisfies foreign keys: holdings
and sites, cohorts and their garment issues, hygiene programmes
and audits, peak plans and their week lines, soil charges and
their grade lines, accommodation blocks and their occupied weeks.
Every column travels -- issue, audit and charge history are the
record, and there are no credentials in this round to exclude.
Customer references are coded strings, so these tables import
without depending on the operational records they name.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "agri_holdings": column_tuple(
        "id code name customer_code region holding_kind status created_by created_at"
    ),
    "agri_sites": column_tuple(
        "id code holding_id name site_kind area_centihectares worker_capacity "
        "status created_by created_at"
    ),
    "agri_cohorts": column_tuple(
        "id code site_id name season starts_on ends_on headcount sets_per_worker "
        "status created_by created_at"
    ),
    "agri_garment_issues": column_tuple(
        "id code cohort_id garment_kind quantity unit_price_cents total_cents "
        "replacement_bps issued_on issued_by returned_quantity lost_quantity "
        "lost_charge_cents status closed_on closed_by created_by created_at"
    ),
    "agri_hygiene_programmes": column_tuple(
        "id code site_id name zone_kind garment_kind wearers changes_per_day "
        "operating_days_per_week unit_price_cents pass_threshold_bps "
        "audit_interval_days starts_on ends_on status created_by created_at"
    ),
    "agri_hygiene_audits": column_tuple(
        "id code programme_id audited_on auditor checks_total checks_passed "
        "score_bps threshold_bps result status corrective_due_on closed_on "
        "closed_by close_note created_by created_at"
    ),
    "agri_peak_plans": column_tuple(
        "id code holding_id name season period_start period_end base_daily_pieces "
        "peak_daily_pieces uplift_bps capacity_pieces forecast_pieces "
        "allocated_pieces shortfall_pieces status planned_by approved_by "
        "approved_on created_by created_at"
    ),
    "agri_peak_lines": column_tuple(
        "id plan_id week_start forecast_pieces allocated_pieces shortfall_pieces"
    ),
    "agri_soil_charges": column_tuple(
        "id code site_id name surcharge_bps base_cents surcharge_cents total_cents "
        "status assessed_on assessed_by decided_by decided_on created_by created_at"
    ),
    "agri_soil_lines": column_tuple(
        "id charge_id grade pieces rate_cents base_cents surcharge_cents total_cents"
    ),
    "agri_accommodation_blocks": column_tuple(
        "id code site_id name beds sets_per_bed changes_per_week unit_price_cents "
        "starts_on ends_on occupied_bed_weeks linen_pieces charge_cents status "
        "created_by created_at"
    ),
    "agri_accommodation_weeks": column_tuple(
        "id block_id week_start occupied_beds linen_pieces charge_cents"
    ),
}
