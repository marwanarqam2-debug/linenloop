"""Piece traceability tables. Composed into the snapshot spec."""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "pieces": column_tuple(
        "id tag tag_kind item_id status plant_id customer_id site_id batch_id "
        "delivery_id commissioned_on wash_count last_scan_at last_location retired_on "
        "retirement_reason created_at "
    ),
    "piece_events": column_tuple(
        "id piece_id event_kind from_status to_status plant_id customer_id site_id "
        "batch_id delivery_id scanned_at actor source note created_at "
    ),
    "scan_imports": column_tuple(
        "id code event_kind source scanned_at plant_id customer_id site_id batch_id "
        "delivery_id total_lines accepted anomalies status actor created_at "
    ),
    "scan_lines": column_tuple("id import_id line_number tag outcome piece_id detail"),
    "piece_life_rules": column_tuple(
        "item_id max_washes max_age_days warn_washes warn_age_days updated_at"
    ),
    "piece_losses": column_tuple(
        "id piece_id customer_id site_id declared_on last_seen_at days_missing "
        "replacement_cents status recovered_on actor created_at "
    ),
}
