"""Energy tables. Composed into the snapshot spec.

Tariffs and bands travel with comparisons and shift plans so a
restored database can re-derive every bill and saving; heat, water,
demand-response and abatement runs carry their day/line detail for
the same reason. Parents precede children for foreign keys
(``plants`` and ``meters`` are exported by earlier domains).
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "energy_tariffs": column_tuple(
        "id code plant_id kind supplier demand_millicents_per_kw standing_cents_per_day "
        "effective_from effective_to status actor created_at "
    ),
    "tariff_bands": column_tuple(
        "id tariff_id name weekday_mask start_minute end_minute millicents_per_kwh"
    ),
    "tariff_comparisons": column_tuple(
        "id code meter_id tariff_a_id tariff_b_id period_start period_end "
        "consumption_milli_kwh peak_milli_kw cost_a_cents cost_b_cents cheaper_code "
        "savings_cents actor created_at "
    ),
    "shift_plans": column_tuple(
        "id code tariff_id planned_for slot_minutes capacity_milli_kw jobs_n "
        "baseline_cost_cents optimised_cost_cents savings_cents baseline_peak_milli_kw "
        "optimised_peak_milli_kw method actor created_at "
    ),
    "shift_plan_jobs": column_tuple(
        "id plan_id job_code earliest_minute latest_finish_minute duration_minutes "
        "power_milli_kw baseline_start_minute chosen_start_minute energy_milli_kwh "
    ),
    "heat_exchangers": column_tuple(
        "id code plant_id name kind effectiveness_bps fouling_derate_bps capex_cents "
        "annual_opex_cents status actor created_at "
    ),
    "heat_recovery_runs": column_tuple(
        "id code exchanger_id hot_litres_per_day cold_litres_per_day hot_in_deci_c "
        "cold_in_deci_c operating_days max_milli_kwh recovered_milli_kwh hot_out_deci_c "
        "cold_out_deci_c fuel_saved_milli_kwh annual_saving_cents payback_months "
        "npv_cents actor params created_at "
    ),
    "reclaim_tanks": column_tuple(
        "id code plant_id name capacity_litres reclaim_bps treatment_removal_bps "
        "max_conc_milli_mg_l status actor created_at "
    ),
    "water_reuse_runs": column_tuple(
        "id code tank_id days rinse_litres_per_day demand_litres_per_day "
        "inflow_conc_milli_mg_l reused_litres freshwater_litres "
        "baseline_freshwater_litres freshwater_saved_litres overflow_litres "
        "blowdown_litres final_level_litres final_conc_milli_mg_l actor created_at "
    ),
    "water_reuse_days": column_tuple(
        "id run_id day_index inflow_litres reused_litres freshwater_litres "
        "overflow_litres blowdown_litres level_litres conc_milli_mg_l "
    ),
    "dr_events": column_tuple(
        "id code plant_id meter_id window_start window_end committed_milli_kw "
        "incentive_millicents_per_kwh penalty_millicents_per_kwh status "
        "baseline_milli_kwh actual_milli_kwh curtailed_milli_kwh performance_bps "
        "incentive_cents penalty_cents net_cents actor created_at settled_at "
    ),
    "abatement_measures": column_tuple(
        "id code plant_id name category capex_cents annual_opex_cents lifetime_years "
        "abatement_kg_per_year energy_saved_milli_kwh_per_year status actor created_at "
    ),
    "abatement_curve_runs": column_tuple(
        "id code discount_bps energy_millicents_per_kwh target_kg measures_n "
        "total_abatement_kg negative_cost_kg selected_kg selected_capex_cents "
        "marginal_cents_per_tonne target_reached actor created_at "
    ),
    "abatement_curve_lines": column_tuple(
        "id run_id measure_id rank annual_cost_cents cents_per_tonne cumulative_kg "
        "cumulative_cost_cents selected "
    ),
}
