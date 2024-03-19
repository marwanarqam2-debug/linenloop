"""Doctor checks for the supply-chain round.

The invariants are the ones the domain enforces on write --
reserving appointments never overlap on a door, cross-dock lines
never sort or load beyond what was expected, graded returns sum
to what was received, dispositions price at the centre rate, a
trolley's location references match its location kind. States an
operator should clear but that corrupt nothing (no-shows, dwell
breaches, lost trolleys, contaminated disposal still pending,
overdue service) are warnings.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "dock_appointments",
        "dock_appointments_overlap",
        "SELECT COUNT(*) AS n FROM dock_appointments a JOIN dock_appointments b ON a.door_id "
        "= b.door_id AND a.id < b.id AND a.status IN ('confirmed', 'checked_in', "
        "'unloading') AND b.status IN ('confirmed', 'checked_in', 'unloading') AND "
        "a.scheduled_start < b.scheduled_end AND b.scheduled_start < a.scheduled_end",
        "no reserving dock appointments overlap on a door",
        "{n} overlapping reserving dock appointment pair(s)",
    ),
    fail(
        "dock_appointments",
        "dock_appointments_completed_without_stamp",
        "SELECT COUNT(*) AS n FROM dock_appointments WHERE status = 'completed' AND "
        "completed_at IS NULL",
        "every completed appointment carries its completion stamp",
        "{n} completed appointment(s) without a completion stamp",
    ),
    fail(
        "dock_appointments",
        "dock_appointments_detention_without_completion",
        "SELECT COUNT(*) AS n FROM dock_appointments WHERE detention_cents > 0 AND status != "
        "'completed'",
        "detention is charged only on completed appointments",
        "{n} appointment(s) charge detention without completing",
    ),
    warn(
        "dock_appointments",
        "dock_appointments_no_shows",
        "SELECT COUNT(*) AS n FROM dock_appointments WHERE status = 'no_show'",
        "no dock appointment has been a no-show",
        "{n} dock appointment no-show(s) on record",
    ),
    fail(
        "crossdock_lines",
        "crossdock_lines_over_accounted",
        "SELECT COUNT(*) AS n FROM crossdock_lines WHERE quantity_sorted + quantity_damaged "
        "> quantity_expected OR quantity_loaded > quantity_sorted",
        "cross-dock lines never sort or load beyond expectation",
        "{n} cross-dock line(s) sorted or loaded beyond expectation",
    ),
    fail(
        "crossdock_shipments",
        "crossdock_departed_without_dwell",
        "SELECT COUNT(*) AS n FROM crossdock_shipments WHERE status = 'departed' AND "
        "(departed_at IS NULL OR dwell_minutes IS NULL)",
        "every departed shipment carries its dwell",
        "{n} departed shipment(s) without dwell",
    ),
    warn(
        "crossdock_shipments",
        "crossdock_dwell_breaches",
        "SELECT COUNT(*) AS n FROM crossdock_shipments WHERE dwell_breach = 1",
        "no cross-dock shipment has breached its dwell target",
        "{n} cross-dock shipment(s) breached dwell targets",
    ),
    fail(
        "crossdock_shipments",
        "crossdock_held_without_origin",
        "SELECT COUNT(*) AS n FROM crossdock_shipments WHERE status = 'held' AND held_from = ''",
        "every held shipment remembers where it was held from",
        "{n} held shipment(s) without an origin status",
    ),
    fail(
        "returns_lines",
        "returns_graded_lines_sum",
        "SELECT COUNT(*) AS n FROM returns_lines l WHERE l.graded = 1 AND (SELECT "
        "COALESCE(SUM(quantity), 0) FROM returns_grade_counts g  WHERE g.line_id = l.id) != "
        "l.quantity_received",
        "graded returns lines sum to the quantity received",
        "{n} graded returns line(s) do not sum to receipt",
    ),
    fail(
        "returns_dispositions",
        "returns_disposition_pricing",
        "SELECT COUNT(*) AS n FROM returns_dispositions d JOIN returns_intakes i ON i.id = "
        "d.intake_id JOIN returns_centres c ON c.id = i.centre_id WHERE d.handling_cents != "
        "d.quantity * CASE d.disposition WHEN 'wash' THEN c.wash_cents_per_piece WHEN "
        "'repair' THEN c.repair_cents_per_piece WHEN 'downgrade' THEN "
        "c.downgrade_cents_per_piece ELSE c.disposal_cents_per_piece END",
        "dispositions price at the centre's declared rates",
        "{n} disposition(s) priced away from centre rates",
    ),
    fail(
        "returns_intakes",
        "returns_closed_with_open_dispositions",
        "SELECT COUNT(*) AS n FROM returns_intakes i WHERE i.status = 'closed' AND EXISTS "
        "(SELECT 1 FROM returns_dispositions d  WHERE d.intake_id = i.id AND d.status != "
        "'completed')",
        "no closed intake has incomplete dispositions",
        "{n} closed intake(s) with incomplete dispositions",
    ),
    warn(
        "returns_dispositions",
        "returns_contaminated_pending",
        "SELECT COUNT(*) AS n FROM returns_dispositions WHERE contaminated = 1 AND status = "
        "'routed'",
        "no contaminated disposal is waiting",
        "{n} contaminated disposal(s) still pending",
    ),
    fail(
        "trolleys",
        "trolleys_location_mismatch",
        "SELECT COUNT(*) AS n FROM trolleys WHERE (location_kind = 'plant' AND "
        "location_plant_id IS NULL) OR (location_kind = 'customer' AND location_customer_id "
        "IS NULL) OR (location_kind = 'vehicle' AND location_vehicle_id IS NULL) OR "
        "(location_kind = 'supplier' AND location_supplier_id IS NULL) OR (location_kind = "
        "'unknown' AND status != 'lost')",
        "every trolley's location references match its location kind",
        "{n} trolley(s) with mismatched location references",
    ),
    warn(
        "trolleys",
        "trolleys_lost",
        "SELECT COUNT(*) AS n FROM trolleys WHERE status = 'lost'",
        "no trolley is lost",
        "{n} trolley(s) lost and unrecovered",
    ),
    fail(
        "trolley_maintenance",
        "trolley_maintenance_state_mismatch",
        "SELECT COUNT(*) AS n FROM trolley_maintenance m JOIN trolleys t ON t.id = "
        "m.trolley_id WHERE m.status = 'in_progress' AND t.status != 'maintenance'",
        "in-progress maintenance means the trolley is in maintenance",
        "{n} maintenance job(s) disagree with trolley status",
    ),
    warn(
        "trolleys",
        "trolleys_service_overdue",
        "SELECT COUNT(*) AS n FROM trolleys WHERE status NOT IN ('lost', 'retired', "
        "'maintenance') AND date(last_service_on, '+' || service_interval_days || ' days') < "
        "date('now')",
        "no trolley is overdue a service",
        "{n} trolley(s) overdue a service",
    ),
)


def supply_health_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
