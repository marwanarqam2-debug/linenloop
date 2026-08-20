"""Attire tables. Composed into the snapshot spec (export v71).

Parents before children so import satisfies foreign keys: garments
and ensembles first, then ensemble pieces, members, seasons and
wearers, then bookings (which reference all of them), the deposit
ledger and damage assessments against bookings, fittings and
alterations against wearers, and cleaning jobs last. Every column
travels -- price snapshots, deposit entries, condition grades and
approval stamps are the hire record, and a snapshot without them
could not prove what a customer was charged or why.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "attire_garments": column_tuple(
        "id code name category size_label colour condition_grade status "
        "daily_rate_cents replacement_cents deposit_bps cleaning_buffer_days "
        "acquired_on created_by created_at"
    ),
    "attire_ensembles": column_tuple(
        "id code name category status daily_rate_cents deposit_bps created_by created_at"
    ),
    "attire_ensemble_pieces": column_tuple("id ensemble_id garment_id role required"),
    "attire_members": column_tuple(
        "id code name tier status discount_bps credits_balance_cents "
        "credits_granted_cents credits_spent_cents joined_on expires_on "
        "created_by created_at"
    ),
    "attire_seasons": column_tuple(
        "id code name category starts_on ends_on uplift_bps status created_by created_at"
    ),
    "attire_wearers": column_tuple(
        "id code name employer chest_cm waist_cm inseam_cm shoe_size_x10 "
        "preferred_fit created_by created_at"
    ),
    "attire_bookings": column_tuple(
        "id code customer member_id garment_id ensemble_id season_id status "
        "starts_on ends_on hire_days daily_rate_cents replacement_cents "
        "buffer_days base_cents uplift_bps uplift_cents gross_cents "
        "discount_bps discount_cents credits_used_cents net_cents "
        "deposit_cents dispatched_on returned_on late_days late_fee_cents "
        "charges_cents extra_due_cents created_by created_at"
    ),
    "attire_deposit_entries": column_tuple("id booking_id kind amount_cents on_date actor note"),
    "attire_damage": column_tuple(
        "id code booking_id garment_id grade status charge_cents "
        "assessed_by assessed_on approved_by approved_on note "
        "created_by created_at"
    ),
    "attire_fittings": column_tuple(
        "id code wearer_id fitter kind on_date slot status completed_on "
        "outcome created_by created_at"
    ),
    "attire_alterations": column_tuple(
        "id code wearer_id garment_id kind status charge_cents tailor "
        "requested_on due_on ready_on collected_on created_by created_at"
    ),
    "attire_cleaning": column_tuple(
        "id code garment_id booking_id kind status queued_on due_on "
        "completed_on cost_cents created_by created_at"
    ),
}
