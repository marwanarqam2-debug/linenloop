"""Doctor checks for the maritime & transport vertical.

Failures are broken invariants the domain enforces on write --
turnaround feasibility arithmetic that does not hold, requirement
lines that do not make the required total, flight loss and charge
arithmetic, depot-cycle shortfall and charge arithmetic, billing
lines that do not sum to their run, port calls carrying more
passengers than the vessel has berths, two active ship programmes
for one vessel class, overlapping port calls for one vessel.
Warnings are states an operator should clear: infeasible
turnarounds still planned, turnarounds awaiting completion, flights
closed with losses, draft billing runs, ship programmes with no
item lines, laid-up vessels still holding planned calls.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "maritime_turnarounds",
        "maritime_turnaround_feasibility",
        "SELECT COUNT(*) AS n FROM maritime_turnarounds WHERE "
        "shortfall_pieces <> MAX(required_pieces - capacity_pieces, 0) "
        "OR feasible <> (shortfall_pieces = 0) OR required_pieces < 0 "
        "OR capacity_pieces < 0 OR window_end <= window_start",
        "turnaround feasibility arithmetic holds",
        "{n} turnaround(s) whose feasibility arithmetic does not hold",
    ),
    fail(
        "maritime_turnarounds",
        "maritime_turnaround_line_totals",
        "SELECT COUNT(*) AS n FROM maritime_turnarounds t "
        "JOIN maritime_ship_programmes p ON p.id = t.programme_id WHERE "
        "EXISTS (SELECT 1 FROM maritime_turnaround_lines l "
        "WHERE l.turnaround_id = t.id) AND t.required_pieces <> "
        "COALESCE((SELECT SUM(required_pieces) FROM maritime_turnaround_lines l "
        "WHERE l.turnaround_id = t.id), 0) "
        "+ t.crew_sets * p.crew_pieces_per_crew",
        "turnaround requirement lines make the required total",
        "{n} turnaround(s) whose lines do not make the required total",
    ),
    fail(
        "maritime_turnarounds",
        "maritime_turnaround_charge",
        "SELECT COUNT(*) AS n FROM maritime_turnarounds WHERE "
        "status = 'completed' AND charge_cents <> delivered_pieces * unit_price_cents",
        "completed turnaround charges match delivered pieces at the snapshot price",
        "{n} completed turnaround(s) whose charge does not match",
    ),
    fail(
        "maritime_flight_services",
        "maritime_flight_loss_arithmetic",
        "SELECT COUNT(*) AS n FROM maritime_flight_services f "
        "JOIN maritime_blanket_programmes p ON p.id = f.programme_id WHERE "
        "f.status IN ('returned', 'closed') AND ("
        "f.loss_count <> MAX(f.uplift_count - f.return_count, 0) "
        "OR f.surplus_count <> MAX(f.return_count - f.uplift_count, 0)) "
        "OR (f.status = 'closed' AND f.charge_cents <> "
        "f.uplift_count * p.unit_price_cents + f.loss_count * p.loss_charge_cents)",
        "flight loss, surplus and charge arithmetic holds",
        "{n} flight service(s) whose loss or charge arithmetic does not hold",
    ),
    fail(
        "maritime_depot_cycles",
        "maritime_cycle_arithmetic",
        "SELECT COUNT(*) AS n FROM maritime_depot_cycles c "
        "JOIN maritime_sleeper_services s ON s.id = c.service_id WHERE "
        "c.status = 'closed' AND ("
        "c.shortfall_sets <> MAX(c.sets_required - c.sets_delivered, 0) "
        "OR c.lost_sets <> MAX(c.sets_delivered - c.sets_collected, 0) "
        "OR c.charge_cents <> c.sets_delivered * s.unit_price_cents "
        "+ c.lost_sets * s.replacement_cents)",
        "depot cycle shortfall, loss and charge arithmetic holds",
        "{n} depot cycle(s) whose arithmetic does not hold",
    ),
    fail(
        "maritime_billing_runs",
        "maritime_billing_reconciliation",
        "SELECT COUNT(*) AS n FROM maritime_billing_runs r WHERE "
        "r.allocated_cents <> r.total_cents OR r.allocated_cents <> "
        "COALESCE((SELECT SUM(amount_cents) FROM maritime_billing_lines l "
        "WHERE l.run_id = r.id), 0)",
        "billing split lines reconcile to run totals exactly",
        "{n} billing run(s) that do not reconcile to their lines",
    ),
    fail(
        "maritime_port_calls",
        "maritime_call_passenger_capacity",
        "SELECT COUNT(*) AS n FROM maritime_port_calls c "
        "JOIN maritime_vessels v ON v.id = c.vessel_id WHERE "
        "c.passengers_disembark > v.berths OR c.passengers_embark > v.berths "
        "OR c.departs_at <= c.arrives_at",
        "port calls carry no more passengers than the vessel has berths",
        "{n} port call(s) over vessel berth capacity or with reversed times",
    ),
    fail(
        "maritime_ship_programmes",
        "maritime_programme_class_unique",
        "SELECT COUNT(*) AS n FROM (SELECT vessel_class FROM "
        "maritime_ship_programmes WHERE status = 'active' "
        "GROUP BY vessel_class HAVING COUNT(*) > 1)",
        "at most one active ship programme per vessel class",
        "{n} vessel class(es) with more than one active ship programme",
    ),
    fail(
        "maritime_port_calls",
        "maritime_vessel_call_overlap",
        "SELECT COUNT(*) AS n FROM maritime_port_calls a "
        "JOIN maritime_port_calls b ON b.vessel_id = a.vessel_id AND b.id > a.id "
        "WHERE a.status IN ('planned', 'confirmed', 'in_port') "
        "AND b.status IN ('planned', 'confirmed', 'in_port') "
        "AND a.arrives_at < b.departs_at AND b.arrives_at < a.departs_at",
        "no vessel holds overlapping live port calls",
        "{n} overlapping live port call pair(s) for one vessel",
    ),
    fail(
        "maritime_voyages",
        "maritime_voyage_dates",
        "SELECT COUNT(*) AS n FROM maritime_voyages WHERE ends_on < starts_on",
        "voyage end dates do not precede their starts",
        "{n} voyage(s) ending before they start",
    ),
    warn(
        "maritime_turnarounds",
        "maritime_turnarounds_infeasible",
        "SELECT COUNT(*) AS n FROM maritime_turnarounds WHERE feasible = 0 "
        "AND status IN ('planned', 'ready', 'in_progress')",
        "no live turnaround is infeasible in its window",
        "{n} live turnaround(s) infeasible in their swap window",
    ),
    warn(
        "maritime_turnarounds",
        "maritime_turnarounds_open",
        "SELECT COUNT(*) AS n FROM maritime_turnarounds "
        "WHERE status IN ('planned', 'ready', 'in_progress')",
        "no turnarounds awaiting completion",
        "{n} turnaround(s) awaiting completion",
    ),
    warn(
        "maritime_flight_services",
        "maritime_flights_with_loss",
        "SELECT COUNT(*) AS n FROM maritime_flight_services "
        "WHERE status = 'closed' AND loss_count > 0",
        "no closed flight services with blanket losses",
        "{n} closed flight service(s) with blanket losses",
    ),
    warn(
        "maritime_billing_runs",
        "maritime_billing_draft",
        "SELECT COUNT(*) AS n FROM maritime_billing_runs WHERE status = 'draft'",
        "no draft maritime billing runs",
        "{n} draft maritime billing run(s) awaiting finalisation",
    ),
    warn(
        "maritime_ship_programmes",
        "maritime_programmes_without_lines",
        "SELECT COUNT(*) AS n FROM maritime_ship_programmes p "
        "WHERE p.status = 'active' AND NOT EXISTS "
        "(SELECT 1 FROM maritime_ship_programme_lines l WHERE l.programme_id = p.id)",
        "every active ship programme itemises its set",
        "{n} active ship programme(s) with no item lines",
    ),
    warn(
        "maritime_vessels",
        "maritime_laid_up_with_calls",
        "SELECT COUNT(*) AS n FROM maritime_vessels v WHERE v.status = 'laid_up' "
        "AND EXISTS (SELECT 1 FROM maritime_port_calls c WHERE c.vessel_id = v.id "
        "AND c.status IN ('planned', 'confirmed'))",
        "no laid-up vessel holds planned port calls",
        "{n} laid-up vessel(s) still holding planned port calls",
    ),
)


def maritime_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
