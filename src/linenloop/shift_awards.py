"""Shift award decisions: eligibility, preview, award, summary."""

from __future__ import annotations

from datetime import datetime, timedelta

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError
from linenloop.roster import assign_shift, assignment_problems
from linenloop.shift_bidding import RECENT_AWARD_DAYS, _interval, get_open_shift, list_bids
from linenloop.skills_matrix import skill_problems
from linenloop.staff import get_staff
from linenloop.workforce_common import (
    BidCandidate,
    bps_of,
    labour_cents,
    rank_bidders,
    rank_reason,
    seniority_days,
)


def bid_problems(db: Database, shift: Row, member: Row) -> list[str]:
    """Every gate a bidder fails for this shift; empty means eligible.

    Cross-role bidding is allowed only through a skill gate: without
    one, the shift's role is the qualification. With one, a trained
    finisher may cover a washer shift their skill level vouches for.
    """
    problems: list[str] = []
    if member["role"] != shift["role"] and shift["skill_id"] is None:
        problems.append(f"role {member['role']} does not match shift role {shift['role']}")
    candidate = _interval(shift)
    problems.extend(
        skill_problems(
            db,
            member,
            shift["skill_id"],
            int(shift["min_level"]),
            candidate.starts_at.date(),
            str(shift["skill_code"] or ""),
        )
    )
    problems.extend(assignment_problems(db, member, str(shift["role"]), candidate))
    # assignment_problems repeats the active check credential_problems
    # also makes for drivers; de-duplicate while keeping order.
    return list(dict.fromkeys(problems))


def _recent_awards(db: Database, staff_id: int, on: datetime) -> int:
    since = (on - timedelta(days=RECENT_AWARD_DAYS)).isoformat(timespec="minutes")
    row = db.query_one(
        "SELECT COUNT(*) AS n FROM shift_awards WHERE staff_id = ? AND awarded_at >= ?",
        (staff_id, since),
    )
    return int(row["n"]) if row else 0


def preview_award(db: Database, shift_code: str) -> list[Row]:
    """Pending bidders in award order, ineligible ones named last.

    A dry run of the award decision with no writes, so a supervisor
    can see who would win and why before committing roster shifts.
    """
    shift = get_open_shift(db, shift_code)
    if shift["status"] != "open":
        raise StateError(f"open shift {shift_code} is {shift['status']}; nothing to award")
    starts = datetime.fromisoformat(str(shift["starts_at"]))
    eligible: list[tuple[BidCandidate, Row]] = []
    ineligible: list[Row] = []
    for bid in list_bids(db, shift_code=shift_code, status="pending", limit=10000):
        member = get_staff(db, str(bid["staff_code"]))
        problems = bid_problems(db, shift, member)
        if problems:
            ineligible.append(
                {
                    "staff_code": bid["staff_code"],
                    "eligible": 0,
                    "rank": None,
                    "reason": "; ".join(problems),
                    "preference_rank": int(bid["preference_rank"]),
                }
            )
        else:
            candidate = BidCandidate(
                str(bid["staff_code"]),
                int(bid["preference_rank"]),
                seniority_days(member["started_on"], starts.date()),
                _recent_awards(db, int(member["id"]), starts),
            )
            eligible.append((candidate, bid))
    ranked = rank_bidders([candidate for candidate, _ in eligible], str(shift["award_policy"]))
    by_code = {candidate.staff_code: candidate for candidate, _ in eligible}
    rows = [
        {
            "staff_code": c.staff_code,
            "eligible": 1,
            "rank": index + 1,
            "reason": rank_reason(c, str(shift["award_policy"])),
            "preference_rank": c.preference_rank,
            "seniority_days": c.seniority_days,
            "recent_awards": c.recent_awards,
        }
        for index, c in enumerate(ranked)
        for c in [by_code[c.staff_code]]
    ]
    return rows + sorted(ineligible, key=lambda row: str(row["staff_code"]))


@mutation
def award_open_shift(db: Database, actor: str, shift_code: str) -> Row:
    """Award up to headcount, writing roster shifts for the winners.

    Winners are re-gated one at a time as roster shifts land, so two
    awards from the same round cannot jointly breach a rest rule.
    Losing eligible bids are rejected, ineligible bids keep their
    reasons, and a shift nobody eligible bid for closes unfilled
    rather than pretending the work is covered.
    """
    shift = get_open_shift(db, shift_code)
    if shift["status"] != "open":
        raise StateError(f"open shift {shift_code} is {shift['status']}; it cannot be awarded")
    preview = preview_award(db, shift_code)
    headcount = int(shift["headcount"])
    winners: list[Row] = []
    for entry in preview:
        bid = db.query_one(
            "SELECT b.* FROM shift_bids b JOIN staff s ON s.id = b.staff_id"
            " WHERE b.open_shift_id = ? AND s.code = ?",
            (shift["id"], entry["staff_code"]),
        )
        if bid is None:  # preview came from these bids; defensive only
            continue
        if not entry["eligible"]:
            db.execute(
                "UPDATE shift_bids SET status = 'ineligible', reason = ?, decided_at = ?"
                " WHERE id = ?",
                (entry["reason"], utc_now(), bid["id"]),
            )
            continue
        if len(winners) >= headcount:
            db.execute(
                "UPDATE shift_bids SET status = 'rejected', reason = ?, decided_at = ?"
                " WHERE id = ?",
                (f"outranked under {shift['award_policy']} policy", utc_now(), bid["id"]),
            )
            continue
        member = get_staff(db, str(entry["staff_code"]))
        problems = bid_problems(db, shift, member)
        if problems:  # an earlier award in this round changed the gates
            db.execute(
                "UPDATE shift_bids SET status = 'ineligible', reason = ?, decided_at = ?"
                " WHERE id = ?",
                ("; ".join(problems), utc_now(), bid["id"]),
            )
            continue
        roster_code = f"{shift_code}-{entry['staff_code']}"[:64]
        roster = assign_shift(
            db,
            actor,
            roster_code,
            str(entry["staff_code"]),
            str(shift["role"]),
            str(shift["starts_at"]),
            str(shift["ends_at"]),
            int(shift["break_minutes"]),
            plant_code=shift["plant_code"],
            notes=f"won open shift {shift_code}",
        )
        cost = labour_cents(int(shift["paid_minutes"]), int(member["hourly_rate_cents"]))
        cursor = db.execute(
            "INSERT INTO shift_awards (open_shift_id, bid_id, staff_id, roster_shift_id,"
            " rank_position, reason, cost_cents, awarded_by, awarded_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                shift["id"],
                bid["id"],
                member["id"],
                roster["id"],
                len(winners) + 1,
                entry["reason"],
                cost,
                actor,
                utc_now(),
            ),
        )
        db.execute(
            "UPDATE shift_bids SET status = 'awarded', reason = ?, decided_at = ? WHERE id = ?",
            (entry["reason"], utc_now(), bid["id"]),
        )
        winners.append(
            {
                "staff_code": entry["staff_code"],
                "roster_shift_code": roster_code,
                "rank_position": len(winners) + 1,
                "cost_cents": cost,
                "award_id": int(cursor.lastrowid or 0),
                "reason": entry["reason"],
            }
        )
    status = "awarded" if len(winners) == headcount else "closed"
    db.execute("UPDATE open_shifts SET status = ? WHERE id = ?", (status, shift["id"]))
    db.audit(
        actor,
        "workforce.open_shift_award",
        "open_shift",
        int(shift["id"]),
        {
            "code": shift_code,
            "winners": [w["staff_code"] for w in winners],
            "unfilled": headcount - len(winners),
        },
    )
    return {
        **get_open_shift(db, shift_code),
        "winners": winners,
        "unfilled": headcount - len(winners),
    }


def list_awards(
    db: Database, staff_code: str | None = None, shift_code: str | None = None, limit: int = 500
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    return db.query(
        "SELECT a.*, o.code AS shift_code, s.code AS staff_code, r.code AS roster_shift_code"
        " FROM shift_awards a JOIN open_shifts o ON o.id = a.open_shift_id"
        " JOIN staff s ON s.id = a.staff_id LEFT JOIN roster_shifts r ON r.id = a.roster_shift_id"
        " WHERE (? IS NULL OR s.code = ?) AND (? IS NULL OR o.code = ?)"
        " ORDER BY a.awarded_at, a.id LIMIT ?",
        (staff_code, staff_code, shift_code, shift_code, limit),
    )


def bidding_summary(db: Database) -> Row:
    """Open work, pending bids and award fill rate at a glance."""
    row = db.query_one(
        "SELECT SUM(status = 'open') AS open_shifts, SUM(status = 'awarded') AS awarded,"
        " SUM(status = 'closed') AS closed_unfilled, COALESCE(SUM(headcount), 0) AS headcount"
        " FROM open_shifts"
    )
    bids = db.query_one(
        "SELECT SUM(status = 'pending') AS pending, SUM(status = 'awarded') AS awarded_bids,"
        " SUM(status = 'ineligible') AS ineligible FROM shift_bids"
    )
    awards = db.query_one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(cost_cents), 0) AS cost FROM shift_awards"
    )
    row, bids, awards = row or {}, bids or {}, awards or {}
    return {
        "open_shifts": int(row.get("open_shifts") or 0),
        "awarded_shifts": int(row.get("awarded") or 0),
        "closed_unfilled": int(row.get("closed_unfilled") or 0),
        "pending_bids": int(bids.get("pending") or 0),
        "ineligible_bids": int(bids.get("ineligible") or 0),
        "awards": int(awards.get("n", 0)),
        "award_cost_cents": int(awards.get("cost", 0)),
        "fill_bps": bps_of(int(awards.get("n", 0)), int(row.get("headcount") or 0)),
    }
