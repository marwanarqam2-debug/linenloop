"""Doctor checks for logistics: territories, zones, fleet and carriers."""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, run_count_checks

_CHECKS: tuple[CountCheckSpec, ...] = (
    (
        "territory_sites",
        "territory_site_exclusivity",
        "SELECT COUNT(*) AS n FROM ( SELECT site_id FROM territory_sites GROUP BY "
        "site_id HAVING COUNT(*) > 1)",
        "every site is in at most one territory",
        "{n} site(s) in more than one territory",
        "fail",
    ),
    (
        "territory_sites",
        "retired_territory_sites",
        "SELECT COUNT(*) AS n FROM territory_sites ts JOIN territories t ON t.id = "
        "ts.territory_id WHERE t.status = 'retired'",
        "retired territories hold no sites",
        "{n} site(s) still in retired territories",
        "fail",
    ),
    (
        "zones",
        "zone_bands",
        "SELECT COUNT(*) AS n FROM zones WHERE min_km_milli < 0 OR max_km_milli <= "
        "min_km_milli OR delivery_fee_cents < 0 OR min_order_cents < 0",
        "zone bands and fees are in range",
        "{n} zone(s) with out-of-range bands or fees",
        "fail",
    ),
    (
        "zones",
        "zone_band_overlap",
        "SELECT COUNT(*) AS n FROM zones a JOIN zones b ON a.plant_id = b.plant_id "
        "AND a.id < b.id AND a.status = 'active' AND b.status = 'active' AND "
        "a.min_km_milli < b.max_km_milli AND b.min_km_milli < a.max_km_milli",
        "active zone bands do not overlap per plant",
        "{n} overlapping active zone band pair(s)",
        "fail",
    ),
    (
        "vehicle_service_schedules",
        "vehicle_schedules",
        "SELECT COUNT(*) AS n FROM vehicle_service_schedules WHERE interval_days IS "
        "NULL AND interval_km IS NULL",
        "every vehicle schedule has an interval",
        "{n} vehicle schedule(s) without an interval",
        "fail",
    ),
    (
        "vehicle_service_schedules",
        "fuel_purchases",
        "SELECT COUNT(*) AS n FROM fuel_purchases WHERE litres_milli <= 0 OR "
        "cost_cents < 0 OR odometer_km < 0",
        "fuel purchases carry litres, cost and odometer",
        "{n} fuel purchase(s) out of range",
        "fail",
    ),
    (
        "driver_shifts",
        "driver_shifts",
        "SELECT COUNT(*) AS n FROM driver_shifts WHERE ends_at <= starts_at OR "
        "break_minutes < 0 OR driving_minutes < 0 OR other_work_minutes < 0",
        "driver shifts end after they start with non-negative minutes",
        "{n} driver shift(s) inconsistent",
        "fail",
    ),
    (
        "pod_records",
        "pod_clean_uniqueness",
        "SELECT COUNT(*) AS n FROM ( SELECT delivery_id FROM pod_records WHERE "
        "exception_kind = 'none' GROUP BY delivery_id HAVING COUNT(*) > 1)",
        "every delivery has at most one clean proof",
        "{n} delivery(ies) with more than one clean proof",
        "fail",
    ),
    (
        "pod_records",
        "pod_photo_metadata",
        "SELECT COUNT(*) AS n FROM pod_records WHERE photo_ref <> '' AND "
        "(length(photo_hash) <> 64 OR photo_taken_at IS NULL OR photo_taken_at > "
        "received_at)",
        "photo proofs carry a hash and a capture time before receipt",
        "{n} photo proof(s) with bad metadata",
        "fail",
    ),
    (
        "route_exceptions",
        "route_exceptions",
        "SELECT COUNT(*) AS n FROM route_exceptions WHERE (status = 'resolved' AND "
        "resolved_at IS NULL) OR (resolved_at IS NOT NULL AND resolved_at < "
        "reported_at)",
        "resolved route exceptions carry a sane resolution time",
        "{n} route exception(s) inconsistent",
        "fail",
    ),
    (
        "carrier_assignments",
        "carrier_assignments",
        "SELECT COUNT(*) AS n FROM carrier_assignments WHERE (route_id IS NULL) = "
        "(delivery_id IS NULL) OR quoted_cents < 0 OR (status IN ('completed', "
        "'invoiced', 'paid') AND actual_cents IS NULL) OR (status = 'paid' AND "
        "paid_on IS NULL)",
        "carrier assignments name one job and settle in order",
        "{n} carrier assignment(s) inconsistent",
        "fail",
    ),
    (
        "carrier_assignments",
        "carrier_rate_overlap",
        "SELECT COUNT(*) AS n FROM carrier_rates a JOIN carrier_rates b ON "
        "a.carrier_id = b.carrier_id AND a.id < b.id AND a.scope_kind = b.scope_kind "
        "AND a.scope_code = b.scope_code AND a.kind = b.kind AND a.effective_from <= "
        "COALESCE(b.effective_to, '9999-12-31') AND b.effective_from <= "
        "COALESCE(a.effective_to, '9999-12-31')",
        "carrier rates do not overlap for a scope and kind",
        "{n} overlapping carrier rate pair(s)",
        "fail",
    ),
)


def logistics_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
