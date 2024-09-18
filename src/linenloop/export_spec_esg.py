"""ESG reporting tables. Composed into the snapshot spec.

Parents before children so import satisfies foreign keys:
definitions and scope mappings first, then reports and their
lines, evidence packs and items, statement runs and statements,
targets and progress, findings and responses, disclosure items
and assessments. Evidence items export their hashes and reference
codes -- the manifest travels with the snapshot, so a restored
database can still verify its packs against its records.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "esg_report_definitions": column_tuple(
        "id code name framework boundary_approach plant_id included_scopes "
        "methodology status created_by created_at"
    ),
    "esg_scope_mappings": column_tuple(
        "id utility_kind scope category effective_from rationale actor created_at"
    ),
    "esg_reports": column_tuple(
        "id code definition_id period_start period_end version status supersedes_id "
        "restatement_reason scope1_grams_milli scope2_grams_milli scope3_grams_milli "
        "total_grams_milli excluded_grams_milli uncategorised_grams_milli "
        "unfactored_kinds load_grams batches intensity_grams_milli_per_kg "
        "disposal_grams disposal_diversion_bps generated_by generated_at "
        "finalised_by finalised_on"
    ),
    "esg_report_lines": column_tuple(
        "id report_id scope category utility_kind quantity_milli grams_milli "
        "factor_grams_per_unit factor_source factor_effective_from metering_rows included"
    ),
    "esg_evidence_packs": column_tuple(
        "id code report_id status manifest_hash items_count complete gaps "
        "waiver_reason created_by created_at sealed_by sealed_on"
    ),
    "esg_evidence_items": column_tuple("id pack_id kind reference_id reference_code sha256 detail"),
    "esg_statement_runs": column_tuple(
        "id code report_id basis total_grams_milli allocated_grams_milli customers "
        "methodology actor created_at"
    ),
    "esg_customer_statements": column_tuple(
        "id code run_id customer_id weight_grams share_bps allocated_grams_milli status created_at"
    ),
    "esg_targets": column_tuple(
        "id code name included_scopes base_year base_grams_milli base_source "
        "target_year reduction_bps target_grams_milli pathway status actor created_at"
    ),
    "esg_target_progress": column_tuple(
        "id target_id year actual_grams_milli source actor created_at"
    ),
    "esg_assurance_findings": column_tuple(
        "id code report_id severity category title detail status raised_by raised_on "
        "due_on closed_by closed_on closure_note created_at"
    ),
    "esg_finding_responses": column_tuple(
        "id finding_id responder response action_plan due_on created_at"
    ),
    "esg_disclosure_items": column_tuple(
        "id code definition_id framework_ref requirement guidance status created_by created_at"
    ),
    "esg_disclosure_assessments": column_tuple(
        "id report_id item_id status evidence_note assessed_by assessed_on "
        "signoff_status signed_by signed_on rejection_reason"
    ),
}
