"""Tender/commercial-depth tables. Composed into the snapshot spec.

Export v35. Parents before children so import satisfies foreign keys:
opportunities before scores, documents, intel, outcomes and build-ups;
bands and authorities before quote approvals (which snapshot them);
contracts/items/customers/rate_cards/experiments are earlier tables.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "tender_opportunities": column_tuple(
        "id code customer_id prospect_name title sector status "
        "estimated_annual_value_cents estimated_pieces term_months deadline_on "
        "incumbent source owner bid_decision bid_score_bps submitted_on created_at "
    ),
    "tender_scores": column_tuple(
        "id tender_id criterion weight_bps score rationale actor created_at"
    ),
    "tender_documents": column_tuple(
        "id tender_id doc_code name kind required status owner due_on completed_on note"
    ),
    "tender_competitors": column_tuple(
        "id code name strengths weaknesses typical_discount_bps status created_at"
    ),
    "tender_competitor_intel": column_tuple(
        "id tender_id competitor_id estimated_price_cents confidence_bps source "
        "observed_on note actor created_at "
    ),
    "tender_outcomes": column_tuple(
        "id tender_id outcome winning_competitor_id our_price_cents winning_price_cents "
        "margin_bps reasons lessons decided_on actor created_at "
    ),
    "tender_price_buildups": column_tuple(
        "id code tender_id status contingency_bps target_margin_bps discount_bps "
        "annual_cost_cents contingency_cents price_before_discount_cents discount_cents "
        "annual_price_cents margin_bps actor created_at finalised_at "
    ),
    "tender_cost_lines": column_tuple(
        "id buildup_id driver description quantity unit_cost_cents amount_cents"
    ),
    "margin_bands": column_tuple(
        "id code name min_margin_bps max_margin_bps approver_role max_discount_bps "
        "requires_second status created_at "
    ),
    "discount_authorities": column_tuple(
        "id role max_discount_bps max_value_cents min_margin_bps created_at"
    ),
    "quote_approvals": column_tuple(
        "id code subject_kind subject_code customer_id revenue_cents cost_cents "
        "margin_bps discount_bps band_code required_role exception_required "
        "exception_reason status requested_by requester_role first_approver "
        "second_approver decision_note created_at decided_at "
    ),
    "contract_variations": column_tuple(
        "id code contract_id kind title description status effective_from "
        "monthly_delta_cents one_off_cents new_minimum_charge_cents new_ends_on "
        "requested_by approved_by applied_on created_at "
    ),
    "contract_variation_lines": column_tuple(
        "id variation_id item_id old_par_level new_par_level old_rental_cents new_rental_cents "
    ),
    "price_experiments": column_tuple(
        "id code experiment_id control_card_id treatment_card_id item_id "
        "unit_cost_cents margin_floor_bps max_discount_bps min_observations_per_arm "
        "max_guardrail_breaches max_revenue_drop_bps status decision actor created_at "
        "started_at ended_at "
    ),
    "price_experiment_observations": column_tuple(
        "id price_experiment_id contract_id variant revenue_cents cost_cents pieces "
        "margin_bps breach observed_on actor created_at "
    ),
    "abc_cost_pools": column_tuple(
        "id code name driver_kind period_start period_end total_cents status created_at"
    ),
    "abc_driver_quantities": column_tuple(
        "id pool_id subject_kind customer_id contract_id quantity"
    ),
    "abc_allocations": column_tuple(
        "id pool_id subject_kind customer_id contract_id quantity allocated_cents"
    ),
}
