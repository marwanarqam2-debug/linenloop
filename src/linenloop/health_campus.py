"""Doctor checks for the campus round.

Failures are broken invariants the domain enforces on write --
terms whose arrival or departure strands the teaching dates or
that overlap a sibling, halls occupied beyond capacity or whose
par does not derive from occupancy and spare ratio, waves outside
their term window or kind place, confirmed by their planner, or
whose daily load does not spread their beds, fixtures whose kit
accounting does not sum to issued or whose charge does not price
from the team, fittings booked beyond capacity or attended beyond
booked, credit balances that disagree with their entries or went
negative, lost property claimed after its deadline or disposed
before it by its finder, and charge runs whose lines do not
reconcile to the total or whose approval was not second-person.
Warnings are states an operator should clear: planned waves,
draft charge runs, unpaid kit charges, held lost property and
teams short of a squad's worth of kit.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "campus_institutions",
        "campus_institution_terms",
        "SELECT COUNT(*) AS n FROM campus_institutions"
        " WHERE kind NOT IN ('university', 'boarding', 'day', 'sports_academy')"
        " OR crew_beds_per_day < 1",
        "institutions carry a known kind and a real crew",
        "{n} institution(s) with impossible kind or crew",
    ),
    fail(
        "campus_terms",
        "campus_term_calendar",
        "SELECT COUNT(*) AS n FROM campus_terms t"
        " WHERE t.arrival_on > t.starts_on OR t.starts_on > t.ends_on"
        " OR t.ends_on > t.departure_on"
        " OR t.status NOT IN ('planned', 'open', 'closed')"
        " OR EXISTS (SELECT 1 FROM campus_terms other"
        "   WHERE other.institution_id = t.institution_id"
        "     AND other.id <> t.id"
        "     AND other.arrival_on <= t.departure_on"
        "     AND other.departure_on >= t.arrival_on)",
        "term calendars bound teaching and never overlap",
        "{n} term(s) with impossible or overlapping calendars",
    ),
    fail(
        "campus_halls",
        "campus_hall_programme",
        "SELECT COUNT(*) AS n FROM campus_halls"
        " WHERE bed_capacity < 1 OR occupied_beds < 0"
        " OR occupied_beds > bed_capacity"
        " OR spare_bps < 0 OR spare_bps > 10000"
        " OR changes_per_week < 1 OR changes_per_week > 14"
        " OR par_sets <> (occupied_beds * (10000 + spare_bps) + 9999) / 10000"
        " OR (status IN ('refurbishing', 'closed') AND occupied_beds <> 0)",
        "halls are occupied within capacity and par derives from occupancy",
        "{n} hall(s) whose occupancy or par does not reconcile",
    ),
    fail(
        "campus_waves",
        "campus_wave_terms",
        "SELECT COUNT(*) AS n FROM campus_waves w"
        " JOIN campus_terms t ON t.id = w.term_id"
        " JOIN campus_halls h ON h.id = w.hall_id"
        " WHERE h.institution_id <> t.institution_id"
        " OR w.beds < 1 OR w.beds > h.bed_capacity"
        " OR w.starts_on < t.arrival_on OR w.ends_on > t.departure_on"
        " OR w.starts_on > w.ends_on"
        " OR w.daily_load_beds <> (w.beds + CAST(julianday(w.ends_on)"
        "     - julianday(w.starts_on) AS INTEGER))"
        "     / (CAST(julianday(w.ends_on) - julianday(w.starts_on)"
        "        AS INTEGER) + 1)"
        " OR (w.kind = 'arrival' AND w.ends_on > t.starts_on)"
        " OR (w.kind = 'departure' AND w.starts_on < t.ends_on)"
        " OR (w.kind = 'midterm' AND (w.starts_on < t.starts_on"
        "     OR w.ends_on > t.ends_on))"
        " OR (w.status IN ('confirmed', 'completed')"
        "     AND (w.confirmed_by = '' OR w.confirmed_on = ''"
        "       OR w.confirmed_on > w.starts_on"
        "       OR LOWER(w.confirmed_by) = LOWER(w.created_by)))"
        " OR (w.status = 'completed' AND (w.completed_on = ''"
        "     OR w.completed_on < w.starts_on))",
        "waves fit their term, hall, crew arithmetic and second person",
        "{n} wave(s) whose terms or confirmation do not reconcile",
    ),
    fail(
        "campus_teams",
        "campus_team_terms",
        "SELECT COUNT(*) AS n FROM campus_teams"
        " WHERE squad_size < 1 OR kit_sets < 0 OR unit_cost_cents < 1"
        " OR damage_bps < 0 OR damage_bps > 10000"
        " OR sport NOT IN ('rugby', 'football', 'hockey', 'netball',"
        "   'cricket', 'rowing', 'athletics', 'basketball', 'other')",
        "teams carry possible squads, stock and kit pricing",
        "{n} team(s) with impossible terms",
    ),
    fail(
        "campus_fixtures",
        "campus_fixture_kit",
        "SELECT COUNT(*) AS n FROM campus_fixtures f"
        " JOIN campus_teams t ON t.id = f.team_id"
        " WHERE f.kits_needed < 1"
        " OR (f.status = 'issued' AND (f.kits_issued <> f.kits_needed"
        "     OR f.issued_on = '' OR f.issued_on > f.fixture_on))"
        " OR (f.status = 'returned' AND ("
        "     f.kits_returned + f.kits_lost + f.kits_damaged <> f.kits_issued"
        "     OR f.returned_on = '' OR f.returned_on < f.issued_on"
        "     OR f.charge_cents <> f.kits_lost * t.unit_cost_cents"
        "       + (2 * f.kits_damaged * t.unit_cost_cents * t.damage_bps"
        "          + 10000) / 20000"
        "     OR (f.charge_cents > 0 AND f.charge_status = 'none')"
        "     OR (f.charge_cents = 0 AND f.charge_status <> 'none')))"
        " OR (f.charge_status IN ('paid', 'waived')"
        "     AND (f.settled_by = '' OR f.settled_on = ''"
        "       OR f.settled_on < f.returned_on))"
        " OR (f.charge_status = 'waived'"
        "     AND LOWER(f.settled_by) = LOWER(f.returned_by))",
        "fixtures account kit set for set and price loss exactly",
        "{n} fixture(s) whose kit or charge does not reconcile",
    ),
    fail(
        "campus_fittings",
        "campus_fitting_capacity",
        "SELECT COUNT(*) AS n FROM campus_fittings"
        " WHERE capacity < 1 OR booked < 0 OR booked > capacity"
        " OR attended < 0 OR attended > booked"
        " OR (status = 'completed' AND (completed_on = ''"
        "     OR completed_on < session_on))"
        " OR (status <> 'completed' AND attended <> 0)",
        "fittings book within capacity and attend within bookings",
        "{n} fitting session(s) with impossible bookings",
    ),
    fail(
        "campus_credit_accounts",
        "campus_credit_balance",
        "SELECT COUNT(*) AS n FROM campus_credit_accounts a"
        " WHERE a.balance_cents < 0"
        " OR a.status NOT IN ('active', 'frozen', 'closed')"
        " OR (a.status = 'closed' AND a.balance_cents <> 0)"
        " OR a.balance_cents <> COALESCE((SELECT SUM(CASE"
        "     WHEN e.kind = 'spend' THEN -e.amount_cents"
        "     ELSE e.amount_cents END)"
        "   FROM campus_credit_entries e WHERE e.account_id = a.id), 0)",
        "credit balances replay exactly from their entries, never negative",
        "{n} credit account(s) whose balance does not replay",
    ),
    fail(
        "campus_credit_entries",
        "campus_credit_entries_terms",
        "SELECT COUNT(*) AS n FROM campus_credit_entries e"
        " JOIN campus_credit_accounts a ON a.id = e.account_id"
        " WHERE e.amount_cents < 1 OR e.balance_after_cents < 0"
        " OR e.entry_on < a.opened_on"
        " OR e.kind NOT IN ('topup', 'spend', 'refund', 'waiver')"
        " OR (e.kind = 'waiver' AND (e.reason = ''"
        "     OR LOWER(e.created_by) = LOWER(a.created_by)))",
        "credit entries are dated, positive and waivers second-person",
        "{n} credit entr(ies) with impossible terms",
    ),
    fail(
        "campus_lost_property",
        "campus_lost_claim_window",
        "SELECT COUNT(*) AS n FROM campus_lost_property"
        " WHERE claim_deadline_on <= found_on"
        " OR kind NOT IN ('kit', 'uniform', 'bedding', 'towel', 'bag',"
        "   'electronics', 'documents', 'other')"
        " OR (status = 'claimed' AND (claimed_by = '' OR claimed_on = ''"
        "     OR claimed_on < found_on OR claimed_on > claim_deadline_on))"
        " OR (status IN ('disposed', 'donated') AND (disposed_on = ''"
        "     OR disposed_on <= claim_deadline_on"
        "     OR disposal_outcome <> status))",
        "lost property is claimed in window and disposed only after it",
        "{n} lost property item(s) whose claim window does not reconcile",
    ),
    fail(
        "campus_charge_runs",
        "campus_charge_run_reconcile",
        "SELECT COUNT(*) AS n FROM campus_charge_runs r"
        " WHERE r.total_cents < 1 OR r.period_start > r.period_end"
        " OR r.basis NOT IN ('hall_capacity', 'hall_occupied', 'team_squad')"
        " OR r.total_cents <> COALESCE((SELECT SUM(amount_cents)"
        "     FROM campus_charge_lines l WHERE l.run_id = r.id), 0)"
        " OR (r.status IN ('approved', 'posted') AND (r.approved_by = ''"
        "     OR r.approved_on = ''"
        "     OR LOWER(r.approved_by) = LOWER(r.prepared_by)))"
        " OR (r.status = 'posted' AND (r.posted_on = ''"
        "     OR r.posted_on < r.approved_on))",
        "charge runs reconcile to the cent and approve second-person",
        "{n} charge run(s) whose lines or approval do not reconcile",
    ),
    fail(
        "campus_charge_lines",
        "campus_charge_line_terms",
        "SELECT COUNT(*) AS n FROM campus_charge_lines l"
        " JOIN campus_charge_runs r ON r.id = l.run_id"
        " WHERE l.weight < 0 OR l.amount_cents < 0"
        " OR (l.weight = 0 AND l.amount_cents <> 0)"
        " OR (l.target_kind = 'hall' AND (l.hall_id IS NULL"
        "     OR l.team_id IS NOT NULL OR r.basis = 'team_squad'))"
        " OR (l.target_kind = 'team' AND (l.team_id IS NULL"
        "     OR l.hall_id IS NOT NULL OR r.basis <> 'team_squad'))",
        "charge lines target one hall or team matching the basis",
        "{n} charge line(s) with impossible targets",
    ),
    warn(
        "campus_waves",
        "campus_waves_planned",
        "SELECT COUNT(*) AS n FROM campus_waves WHERE status = 'planned'",
        "no changeover waves left unconfirmed",
        "{n} changeover wave(s) left unconfirmed",
    ),
    warn(
        "campus_charge_runs",
        "campus_charge_runs_draft",
        "SELECT COUNT(*) AS n FROM campus_charge_runs WHERE status = 'draft'",
        "no charge runs left in draft",
        "{n} charge run(s) left in draft",
    ),
    warn(
        "campus_fixtures",
        "campus_fixture_charges_unpaid",
        "SELECT COUNT(*) AS n FROM campus_fixtures WHERE charge_status = 'unpaid'",
        "no kit charges unpaid",
        "{n} kit charge(s) unpaid",
    ),
    warn(
        "campus_lost_property",
        "campus_lost_held",
        "SELECT COUNT(*) AS n FROM campus_lost_property WHERE status = 'held'",
        "no lost property still held",
        "{n} lost property item(s) still held",
    ),
    warn(
        "campus_teams",
        "campus_teams_short",
        "SELECT COUNT(*) AS n FROM campus_teams WHERE status = 'active' AND kit_sets < squad_size",
        "every active team holds a squad's worth of kit",
        "{n} active team(s) short of a squad's worth of kit",
    ),
)


def campus_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
