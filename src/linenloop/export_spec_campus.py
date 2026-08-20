"""Campus tables. Composed into the snapshot spec (export v70).

Parents before children so import satisfies foreign keys:
institutions first, then their terms, halls, teams, fittings,
credit accounts and lost property, then the waves that join terms
to halls, the fixtures that join teams to kit charges, the credit
entries that prove every balance, and charge runs with their
apportioned lines. Every column travels -- par levels, crew loads,
claim deadlines, charge stamps and balance-after figures are the
operating record, and a snapshot without them could not prove why
a hall held the linen it held or a student owed what they owed.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "campus_institutions": column_tuple(
        "id code name kind city crew_beds_per_day created_by created_at"
    ),
    "campus_terms": column_tuple(
        "id code institution_id label starts_on ends_on arrival_on "
        "departure_on status created_by created_at"
    ),
    "campus_halls": column_tuple(
        "id code institution_id name bed_capacity occupied_beds spare_bps "
        "changes_per_week par_sets status created_by created_at"
    ),
    "campus_teams": column_tuple(
        "id code institution_id name sport squad_size kit_sets "
        "unit_cost_cents damage_bps status created_by created_at"
    ),
    "campus_fittings": column_tuple(
        "id code institution_id cohort session_on capacity booked attended "
        "status completed_on created_by created_at"
    ),
    "campus_credit_accounts": column_tuple(
        "id code institution_id student_code balance_cents status opened_on created_by created_at"
    ),
    "campus_lost_property": column_tuple(
        "id code institution_id hall_id kind description found_on "
        "claim_deadline_on status claimed_by claimed_on disposed_on "
        "disposal_outcome created_by created_at"
    ),
    "campus_waves": column_tuple(
        "id code term_id hall_id kind starts_on ends_on beds "
        "daily_load_beds status confirmed_by confirmed_on completed_on "
        "created_by created_at"
    ),
    "campus_fixtures": column_tuple(
        "id code team_id opponent_code fixture_on kits_needed kits_issued "
        "kits_returned kits_lost kits_damaged charge_cents charge_status "
        "status issued_on returned_on returned_by settled_by settled_on "
        "created_by created_at"
    ),
    "campus_credit_entries": column_tuple(
        "id account_id kind amount_cents balance_after_cents entry_on "
        "reference reason created_by created_at"
    ),
    "campus_charge_runs": column_tuple(
        "id code institution_id term_id label basis period_start period_end "
        "total_cents status prepared_by approved_by approved_on posted_on "
        "created_by created_at"
    ),
    "campus_charge_lines": column_tuple(
        "id run_id target_kind hall_id team_id target_code weight amount_cents"
    ),
}
