"""Care & education tables. Composed into the snapshot spec.

Parents before children so import satisfies foreign keys. People are
synthetic codes, so a snapshot carries no personal data; locker drops
export only the pickup-code hash, never a usable code.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "careedu_institutions": column_tuple(
        "id code customer_id kind name safeguarding_required retention_days status "
        "created_by created_at "
    ),
    "careedu_houses": column_tuple(
        "id code institution_id kind name capacity_people status created_by created_at "
    ),
    "careedu_people": column_tuple(
        "id code institution_id house_id kind room_code billing_mode split_bps status "
        "joined_on left_on created_by created_at "
    ),
    "careedu_bags": column_tuple(
        "id code person_id kind segregation capacity_grams status created_by created_at "
    ),
    "careedu_garments": column_tuple(
        "id code person_id bag_id item_id category label_code replacement_cents "
        "status created_by created_at "
    ),
    "careedu_segregation_rules": column_tuple(
        "id code institution_id segregation wash_program max_load_grams "
        "double_bag_required status created_by created_at "
    ),
    "careedu_collections": column_tuple(
        "id code institution_id person_id bag_id segregation pieces weight_grams "
        "double_bagged collected_on due_on status returned_on created_by created_at "
    ),
    "careedu_collection_items": column_tuple(
        "id collection_id garment_id category quantity segregation actor created_at "
    ),
    "careedu_collectors": column_tuple(
        "id code institution_id person_id collector_ref relationship valid_from "
        "valid_to status revoked_on revoke_reason created_by created_at "
    ),
    "careedu_handovers": column_tuple(
        "id code collection_id collector_id witness_ref pieces_returned handed_on "
        "status created_by created_at "
    ),
    "careedu_access_log": column_tuple(
        "id institution_id person_id action reason occurred_on actor created_at "
    ),
    "careedu_terms": column_tuple(
        "id code institution_id kind name starts_on ends_on demand_bps par_bps status "
        "created_by created_at "
    ),
    "careedu_par_levels": column_tuple(
        "id institution_id item_id base_par min_par actor created_at "
    ),
    "careedu_demand_profiles": column_tuple(
        "id code institution_id kind pieces_per_person_week sports_kits_per_week "
        "status created_by created_at "
    ),
    "careedu_plans": column_tuple(
        "id code institution_id name price_cents credits_per_period period_days "
        "rollover_cap overage_cents status created_by created_at "
    ),
    "careedu_subscriptions": column_tuple(
        "id code person_id plan_id starts_on ends_on status created_by created_at "
    ),
    "careedu_credit_ledger": column_tuple(
        "id subscription_id kind credits occurred_on reference actor created_at "
    ),
    "careedu_lockers": column_tuple(
        "id code institution_id location status created_by created_at "
    ),
    "careedu_drops": column_tuple(
        "id code person_id subscription_id locker_id dropped_on status "
        "pickup_code_hash picked_up_on created_by created_at "
    ),
    "careedu_lost_property": column_tuple(
        "id code institution_id person_id category description found_on "
        "retention_until status claimed_by_collector_id witness_ref disposed_on "
        "disposal_method created_by created_at "
    ),
    "careedu_charges": column_tuple(
        "id code institution_id person_id kind amount_cents person_cents "
        "institution_cents split_bps period_start period_end reference status "
        "settled_on created_by created_at "
    ),
}
