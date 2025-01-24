"""International operations tables. Composed into the snapshot spec.

Parents before children so import satisfies foreign keys: regions,
countries and assignments, commodity codes and tariffs, transfers
with their lines and events, declarations with their events,
languages, templates, strings and translations, windows and
exceptions, then compliance reports and their lines. Duty snapshots
on transfer lines travel with the snapshot, so a restored database
still shows the rate behind every duty figure.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "intl_regions": column_tuple("id code name status created_by created_at"),
    "intl_countries": column_tuple(
        "id code name region_id iso2 currency_code default_language timezone "
        "status created_by created_at"
    ),
    "intl_plant_assignments": column_tuple(
        "id code plant_id country_id role timezone effective_from effective_to "
        "status created_by created_at ended_by ended_on end_reason"
    ),
    "intl_commodity_codes": column_tuple("id code description unit status created_by created_at"),
    "intl_tariff_rates": column_tuple(
        "id code origin_country_id dest_country_id commodity_id rate_bps "
        "specific_cents_per_unit minimum_duty_cents effective_from effective_to "
        "status source created_by created_at"
    ),
    "intl_transfers": column_tuple(
        "id code origin_plant_id dest_plant_id origin_country_id dest_country_id "
        "status ship_on expected_on pieces declared_cents duty_cents weight_grams "
        "created_by created_at declared_by declared_on received_on cancel_reason"
    ),
    "intl_transfer_lines": column_tuple(
        "id transfer_id item_id commodity_id quantity unit_value_cents "
        "declared_cents weight_grams tariff_rate_id rate_bps "
        "specific_cents_per_unit minimum_duty_cents duty_cents"
    ),
    "intl_transfer_events": column_tuple(
        "id transfer_id from_status to_status actor on_date note created_at"
    ),
    "intl_customs_declarations": column_tuple(
        "id code transfer_id status broker_ref filed_by filed_on declared_cents "
        "duty_cents lines_count decided_by decided_on decision_note "
        "created_by created_at"
    ),
    "intl_declaration_events": column_tuple(
        "id declaration_id from_status to_status actor on_date note created_at"
    ),
    "intl_languages": column_tuple(
        "id code name native_name direction status created_by created_at"
    ),
    "intl_templates": column_tuple(
        "id code name document_kind source_language status created_by created_at"
    ),
    "intl_template_strings": column_tuple(
        "id template_id string_key source_text placeholders created_by created_at"
    ),
    "intl_translations": column_tuple(
        "id template_id language_id string_key translated_text status translator "
        "reviewed_by reviewed_on created_at updated_at"
    ),
    "intl_delivery_windows": column_tuple(
        "id code plant_id country_id weekdays local_start local_end timezone "
        "status created_by created_at"
    ),
    "intl_schedule_exceptions": column_tuple(
        "id code window_id on_date kind local_start local_end reason status created_by created_at"
    ),
    "intl_compliance_reports": column_tuple(
        "id code period_start period_end country_id status transfers "
        "declared_cents duty_cents held rejected missing_declarations "
        "incomplete_languages generated_by generated_at finalised_by finalised_on"
    ),
    "intl_compliance_lines": column_tuple(
        "id report_id country_id transfers declared_cents duty_cents held missing_declarations"
    ),
}
