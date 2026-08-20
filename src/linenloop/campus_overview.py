"""Campus readiness digest: what the operator asks each morning.

Counts the estate (institutions, open halls, occupied beds, par
sets held, weekly washes), the calendar (waves planned or
confirmed inside the window, fittings still to run), the money
(credit liability owed to students, kit charges unpaid, charge
runs drafted or approved but not posted) and the neglect pile
(lost property held past its claim deadline, teams whose kit stock
has fallen below squad size). ``ready`` is false exactly when
something is already owed, overdue or unstaffable in fact: an
overdue lost-property decision, an unpaid kit charge, a draft
charge run nobody approved, or a team that cannot field a kitted
squad. Planned waves and scheduled fittings are merely the
calendar doing its job. Dates are explicit; the window only
bounds which waves and fittings count as upcoming.
"""

from __future__ import annotations

from datetime import timedelta

from linenloop import validation as v
from linenloop.campus_lost import overdue_lost
from linenloop.campus_reports import credit_report, kit_report, occupancy_report
from linenloop.db import Database, Row


def _count(db: Database, sql: str, params: tuple[object, ...] = ()) -> int:
    row = db.query_one(sql, params)
    return int(row["n"]) if row else 0


def _institution_breakdown(db: Database) -> list[Row]:
    """The digest split per institution, so a problem has an address.

    Estate totals say something is owed or overdue; the breakdown
    says where. Each row carries that institution's occupied beds,
    par, credit liability, unpaid kit charges and held lost
    property, recomputed from the same reports the totals use so
    the parts always sum to the whole they explain.
    """
    halls = occupancy_report(db)
    kits = kit_report(db)
    credits = {str(row["institution_code"]): row for row in credit_report(db)}
    rows = db.query("SELECT code, kind FROM campus_institutions ORDER BY code")
    breakdown: list[Row] = []
    for institution in rows:
        code = str(institution["code"])
        mine_halls = [row for row in halls if row["institution_code"] == code]
        mine_kits = [row for row in kits if row["institution_code"] == code]
        breakdown.append(
            {
                "institution_code": code,
                "kind": institution["kind"],
                "open_halls": sum(1 for row in mine_halls if row["status"] == "open"),
                "occupied_beds": sum(int(row["occupied_beds"]) for row in mine_halls),
                "par_sets": sum(int(row["par_sets"]) for row in mine_halls),
                "credit_liability_cents": int(
                    credits.get(code, {"liability_cents": 0})["liability_cents"]
                ),
                "unpaid_kit_charge_cents": sum(
                    int(row["unpaid_charge_cents"]) for row in mine_kits
                ),
                "held_lost_property": _count(
                    db,
                    "SELECT COUNT(*) AS n FROM campus_lost_property l"
                    " JOIN campus_institutions i ON i.id = l.institution_id"
                    " WHERE i.code = ? AND l.status = 'held'",
                    (code,),
                ),
            }
        )
    return breakdown


def campus_overview(db: Database, as_of: str, window_days: int = 30) -> Row:
    """The readiness digest as of an explicit date and window."""
    day = v.parse_date(as_of, "as of date")
    v.require_int(window_days, "window days", 0, 3650)
    horizon = (day + timedelta(days=window_days)).isoformat()
    halls = occupancy_report(db)
    open_halls = [row for row in halls if row["status"] == "open"]
    kits = kit_report(db)
    credits = credit_report(db)
    overdue = overdue_lost(db, as_of)
    unpaid_cents = sum(int(row["unpaid_charge_cents"]) for row in kits)
    short_teams = [row for row in kits if row["short_of_squad"] and row["status"] == "active"]
    # The blockers behind ``ready``, named one by one: a boolean
    # tells the operator to worry, the list tells them what to do.
    blockers: list[str] = []
    if overdue:
        blockers.append(f"{len(overdue)} lost property item(s) past claim deadline")
    if unpaid_cents:
        blockers.append(f"{unpaid_cents} cents of kit charges unpaid")
    short_codes = ", ".join(str(row["team_code"]) for row in short_teams)
    if short_teams:
        blockers.append(f"team(s) short of a squad's kit: {short_codes}")
    draft_runs = _count(db, "SELECT COUNT(*) AS n FROM campus_charge_runs WHERE status = 'draft'")
    if draft_runs:
        blockers.append(f"{draft_runs} charge run(s) still in draft")
    return {
        "as_of": day.isoformat(),
        "window_days": window_days,
        "institutions": _count(db, "SELECT COUNT(*) AS n FROM campus_institutions"),
        "open_halls": len(open_halls),
        "bed_capacity": sum(int(row["bed_capacity"]) for row in open_halls),
        "occupied_beds": sum(int(row["occupied_beds"]) for row in open_halls),
        "par_sets": sum(int(row["par_sets"]) for row in open_halls),
        "weekly_washes": sum(int(row["weekly_washes"]) for row in open_halls),
        "active_teams": _count(
            db, "SELECT COUNT(*) AS n FROM campus_teams WHERE status = 'active'"
        ),
        "teams_short_of_squad": len(short_teams),
        "upcoming_waves": _count(
            db,
            "SELECT COUNT(*) AS n FROM campus_waves"
            " WHERE status IN ('planned', 'confirmed')"
            " AND starts_on BETWEEN ? AND ?",
            (day.isoformat(), horizon),
        ),
        "unconfirmed_waves": _count(
            db,
            "SELECT COUNT(*) AS n FROM campus_waves WHERE status = 'planned'"
            " AND starts_on BETWEEN ? AND ?",
            (day.isoformat(), horizon),
        ),
        "upcoming_fittings": _count(
            db,
            "SELECT COUNT(*) AS n FROM campus_fittings"
            " WHERE status = 'scheduled' AND session_on BETWEEN ? AND ?",
            (day.isoformat(), horizon),
        ),
        "credit_accounts": sum(int(row["accounts"]) for row in credits),
        "credit_liability_cents": sum(int(row["liability_cents"]) for row in credits),
        "unpaid_kit_charge_cents": unpaid_cents,
        "draft_charge_runs": draft_runs,
        "approved_charge_runs": _count(
            db, "SELECT COUNT(*) AS n FROM campus_charge_runs WHERE status = 'approved'"
        ),
        "overdue_lost_property": len(overdue),
        "held_lost_property": _count(
            db, "SELECT COUNT(*) AS n FROM campus_lost_property WHERE status = 'held'"
        ),
        "by_institution": _institution_breakdown(db),
        "blockers": blockers,
        "ready": not overdue and unpaid_cents == 0 and draft_runs == 0 and not short_teams,
    }
