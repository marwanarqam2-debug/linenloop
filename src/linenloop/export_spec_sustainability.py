"""Sustainability and lifecycle tables. Composed into the snapshot spec."""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "emission_factors": column_tuple(
        "id utility_kind grams_co2e_per_unit effective_from source created_at"
    ),
    "sustainability_targets": column_tuple(
        "id code plant_id metric target_milli period_start period_end created_at"
    ),
    "textile_disposals": column_tuple(
        "id code item_id piece_tag quantity weight_grams route reason destination "
        "disposed_on actor created_at "
    ),
    "wearers": column_tuple("id code customer_id site_id name department status created_at"),
    "fitting_profiles": column_tuple(
        "id wearer_id item_id size_label sets_issued measured_on notes"
    ),
    "size_exchanges": column_tuple(
        "id code wearer_id item_id from_size to_size quantity reason exchanged_on actor created_at "
    ),
    "room_types": column_tuple(
        "id code customer_id site_id name rooms occupancy_bps par_sets_milli status created_at "
    ),
    "room_type_lines": column_tuple("id room_type_id item_id pieces_per_room_milli"),
}
