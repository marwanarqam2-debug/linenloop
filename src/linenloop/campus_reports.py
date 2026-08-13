"""Campus reporting: occupancy, kit loss and credit liability.

Three readings an operator asks for. Occupancy by hall states
capacity, occupied beds, occupancy in basis points, the par level
held and the weekly washes the programme generates, because a
hall's cost is driven by washes while its stock is driven by par
and the two must not be confused. Kit reporting by team states
issued, returned, lost and damaged with the loss rate in basis
points and its denominator beside it -- a rate without its base
is a rumour -- plus charges still unpaid, which is money the
institution is owed. Credit reporting by institution states the
liability the laundry holds for students: accounts, balances,
and lifetime top-ups against spending, so prepaid money is never
mistaken for revenue. Every figure is exact integer cents or
basis points recomputed from stored rows; grouping keys are the
estate itself, never a label somebody typed.
"""

from __future__ import annotations

from linenloop.arithmetic import ratio_bps
from linenloop.campus_common import occupancy_bps
from linenloop.campus_institutions import get_institution
from linenloop.db import Database, Row


def _institution_id(db: Database, institution_code: str | None) -> int | None:
    if not institution_code:
        return None
    return int(get_institution(db, institution_code)["id"])


def occupancy_report(db: Database, institution_code: str | None = None) -> list[Row]:
    """Every hall's occupancy, par and weekly wash load, by code."""
    institution_id = _institution_id(db, institution_code)
    rows = db.query(
        "SELECT h.code AS hall_code, i.code AS institution_code, h.name,"
        " h.status, h.bed_capacity, h.occupied_beds, h.spare_bps,"
        " h.changes_per_week, h.par_sets"
        " FROM campus_halls h JOIN campus_institutions i"
        "   ON i.id = h.institution_id"
        " WHERE (? IS NULL OR h.institution_id = ?) ORDER BY h.code",
        (institution_id, institution_id),
    )
    for row in rows:
        row["occupancy_bps"] = occupancy_bps(int(row["occupied_beds"]), int(row["bed_capacity"]))
        row["weekly_washes"] = int(row["occupied_beds"]) * int(row["changes_per_week"])
        row["free_beds"] = int(row["bed_capacity"]) - int(row["occupied_beds"])
    return rows


def kit_report(db: Database, institution_code: str | None = None) -> list[Row]:
    """Kit issued, lost and owed per team, loss rate with its base."""
    institution_id = _institution_id(db, institution_code)
    rows = db.query(
        "SELECT t.code AS team_code, i.code AS institution_code, t.sport,"
        " t.status, t.squad_size, t.kit_sets,"
        " COALESCE(SUM(f.kits_issued), 0) AS kits_issued,"
        " COALESCE(SUM(f.kits_returned), 0) AS kits_returned,"
        " COALESCE(SUM(f.kits_lost), 0) AS kits_lost,"
        " COALESCE(SUM(f.kits_damaged), 0) AS kits_damaged,"
        " COALESCE(SUM(CASE WHEN f.charge_status = 'unpaid'"
        "   THEN f.charge_cents ELSE 0 END), 0) AS unpaid_charge_cents,"
        " COALESCE(SUM(CASE WHEN f.charge_status = 'waived'"
        "   THEN f.charge_cents ELSE 0 END), 0) AS waived_charge_cents"
        " FROM campus_teams t"
        " JOIN campus_institutions i ON i.id = t.institution_id"
        " LEFT JOIN campus_fixtures f ON f.team_id = t.id"
        " WHERE (? IS NULL OR t.institution_id = ?)"
        " GROUP BY t.id ORDER BY t.code",
        (institution_id, institution_id),
    )
    for row in rows:
        # Loss rate counts sets not returned whole over sets issued;
        # damaged sets are in the numerator because they left stock.
        row["loss_bps"] = ratio_bps(
            int(row["kits_lost"]) + int(row["kits_damaged"]),
            int(row["kits_issued"]),
        )
        row["short_of_squad"] = int(row["kit_sets"]) < int(row["squad_size"])
    return rows


def credit_report(db: Database, institution_code: str | None = None) -> list[Row]:
    """Prepaid credit liability per institution, movements beside it."""
    institution_id = _institution_id(db, institution_code)
    rows = db.query(
        "SELECT i.code AS institution_code, i.kind,"
        " COUNT(DISTINCT a.id) AS accounts,"
        " COALESCE(SUM(a.balance_cents), 0) AS liability_cents"
        " FROM campus_institutions i"
        " LEFT JOIN campus_credit_accounts a ON a.institution_id = i.id"
        " WHERE (? IS NULL OR i.id = ?) GROUP BY i.id ORDER BY i.code",
        (institution_id, institution_id),
    )
    for row in rows:
        movements = db.query_one(
            "SELECT"
            " COALESCE(SUM(CASE WHEN e.kind = 'topup'"
            "   THEN e.amount_cents ELSE 0 END), 0) AS topups_cents,"
            " COALESCE(SUM(CASE WHEN e.kind = 'spend'"
            "   THEN e.amount_cents ELSE 0 END), 0) AS spending_cents,"
            " COALESCE(SUM(CASE WHEN e.kind = 'refund'"
            "   THEN e.amount_cents ELSE 0 END), 0) AS refunds_cents,"
            " COALESCE(SUM(CASE WHEN e.kind = 'waiver'"
            "   THEN e.amount_cents ELSE 0 END), 0) AS waivers_cents"
            " FROM campus_credit_entries e"
            " JOIN campus_credit_accounts a ON a.id = e.account_id"
            " JOIN campus_institutions i ON i.id = a.institution_id"
            " WHERE i.code = ?",
            (row["institution_code"],),
        )
        if movements:
            row.update(movements)
        # The liability must equal money in minus money spent; the
        # report states both so a drift would be visible, not hidden.
        row["reconciles"] = int(row["liability_cents"]) == (
            int(row["topups_cents"])
            - int(row["spending_cents"])
            + int(row["refunds_cents"])
            + int(row["waivers_cents"])
        )
    return rows


def charge_report(db: Database, institution_code: str | None = None) -> list[Row]:
    """Charge runs by status: drafted, approved and posted totals."""
    institution_id = _institution_id(db, institution_code)
    rows = db.query(
        "SELECT status, COUNT(*) AS runs,"
        " COALESCE(SUM(total_cents), 0) AS total_cents"
        " FROM campus_charge_runs"
        " WHERE (? IS NULL OR institution_id = ?)"
        " GROUP BY status ORDER BY status",
        (institution_id, institution_id),
    )
    by_status = {str(row["status"]): row for row in rows}
    return [
        by_status.get(status, {"status": status, "runs": 0, "total_cents": 0})
        for status in ("draft", "approved", "posted", "cancelled")
    ]


def fitting_report(db: Database, institution_code: str | None = None) -> list[Row]:
    """Fitting demand and attendance per cohort, rate with its base.

    Sessions are grouped by cohort because that is the unit intake
    planning repeats: how many seats were offered, booked and
    attended, and how much demand cancellation turned away. A
    cohort whose attendance rate is low needs reminders, not more
    rooms; one booked to capacity with a waitlist of cancelled
    sessions needs rooms, and the two readings must not blur.
    """
    institution_id = _institution_id(db, institution_code)
    rows = db.query(
        "SELECT i.code AS institution_code, f.cohort,"
        " COUNT(*) AS sessions,"
        " COALESCE(SUM(f.capacity), 0) AS capacity,"
        " COALESCE(SUM(f.booked), 0) AS booked,"
        " COALESCE(SUM(f.attended), 0) AS attended,"
        " COALESCE(SUM(CASE WHEN f.status = 'cancelled'"
        "   THEN f.booked ELSE 0 END), 0) AS turned_away"
        " FROM campus_fittings f"
        " JOIN campus_institutions i ON i.id = f.institution_id"
        " WHERE (? IS NULL OR f.institution_id = ?)"
        " GROUP BY i.id, f.cohort ORDER BY i.code, f.cohort",
        (institution_id, institution_id),
    )
    for row in rows:
        row["attendance_bps"] = ratio_bps(int(row["attended"]), int(row["booked"]))
        row["booking_bps"] = ratio_bps(int(row["booked"]), int(row["capacity"]))
    return rows
