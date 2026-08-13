"""Sports teams and the kit stock they draw on.

A team is a squad with a kit programme: how many players take the
field, how many complete kit sets the institution holds for them,
what a set costs to replace and what ratio of that cost damage is
charged at. Stock is a count of sets, not a promise -- fixtures
issue against what is actually available once sets already out are
subtracted, and a team whose stock falls below its squad size is
surfaced rather than silently short on match day. Restocking adds
sets by explicit count with the reason in the audit trail; there
is no silent adjustment, because kit that appears or vanishes
without a dated act is how loss charges lose their meaning. A
retired team issues nothing further but keeps its fixture history,
so last season's loss rate stays readable after the squad folds.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.campus_common import SPORTS, require_bps, require_cents, require_count
from linenloop.campus_institutions import get_institution
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    stamp,
)

TEAM_STATUSES = ("active", "suspended", "retired")
_TEAM_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
_TEAM_SELECT = (
    "SELECT x.*, i.code AS institution_code FROM campus_teams x"
    " JOIN campus_institutions i ON i.id = x.institution_id"
)


def kits_out(db: Database, team_id: int) -> int:
    """Sets currently issued and not yet returned for a team."""
    row = db.query_one(
        "SELECT COALESCE(SUM(kits_issued), 0) AS n FROM campus_fixtures"
        " WHERE team_id = ? AND status = 'issued'",
        (team_id,),
    )
    return int(row["n"]) if row else 0


def _decorate(db: Database, team: Row) -> Row:
    out = kits_out(db, int(team["id"]))
    team["kits_out"] = out
    team["kits_available"] = int(team["kit_sets"]) - out
    team["short_of_squad"] = int(team["kit_sets"]) < int(team["squad_size"])
    return team


@mutation
def add_team(
    db: Database,
    actor: str,
    code: str,
    institution_code: str,
    name: str,
    sport: str,
    squad_size: int,
    kit_sets: int,
    unit_cost_cents: int,
    damage_bps: int,
) -> Row:
    """Register a team with its squad, stock and kit pricing.

    Unit cost and damage ratio are stated at registration because
    every later loss charge is priced from them; a charge invented
    at return time would be a negotiation, not a programme.
    """
    institution = get_institution(db, institution_code)
    create_coded(
        db,
        actor,
        "campus_teams",
        "campus_team",
        "team",
        {
            "code": v.require_code(code, "team code"),
            "institution_id": institution["id"],
            "name": v.require_text(name, "team name"),
            "sport": v.require_choice(sport, SPORTS, "sport"),
            "squad_size": require_count(squad_size, "squad size", 1, 500),
            "kit_sets": require_count(kit_sets, "kit sets", 0, 100_000),
            "unit_cost_cents": require_cents(unit_cost_cents, "kit unit cost cents", 1),
            "damage_bps": require_bps(damage_bps, "damage basis points"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_team(db, code)


def get_team(db: Database, code: str) -> Row:
    return _decorate(db, fetch_coded_row(db, _TEAM_SELECT, code, "team"))


def list_teams(
    db: Database,
    institution_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, TEAM_STATUSES)
    institution_id: int | None = None
    if institution_code:
        institution_id = int(get_institution(db, institution_code)["id"])
    rows = list_select(
        db,
        _TEAM_SELECT,
        "x.code",
        limit,
        ("x.institution_id", institution_id),
        ("x.status", cleaned),
    )
    return [_decorate(db, row) for row in rows]


def team_detail(db: Database, code: str) -> Row:
    """One team with its fixtures and lifetime kit accounting."""
    team = get_team(db, code)
    team["fixtures"] = db.query(
        "SELECT code, opponent_code, fixture_on, kits_needed, kits_issued,"
        " kits_returned, kits_lost, kits_damaged, charge_cents,"
        " charge_status, status FROM campus_fixtures"
        " WHERE team_id = ? ORDER BY fixture_on, code",
        (team["id"],),
    )
    totals = db.query_one(
        "SELECT COALESCE(SUM(kits_issued), 0) AS issued,"
        " COALESCE(SUM(kits_returned), 0) AS returned,"
        " COALESCE(SUM(kits_lost), 0) AS lost,"
        " COALESCE(SUM(kits_damaged), 0) AS damaged,"
        " COALESCE(SUM(CASE WHEN charge_status = 'unpaid'"
        "   THEN charge_cents ELSE 0 END), 0) AS unpaid_charge_cents"
        " FROM campus_fixtures WHERE team_id = ?",
        (team["id"],),
    )
    if totals:
        team.update(totals)
    return team


@mutation
def restock_team(db: Database, actor: str, code: str, sets: int, reason: str) -> Row:
    """Add kit sets to stock, reasoned, so stock movements audit.

    Only additions live here: sets leave stock through fixture loss,
    which prices them, never through a quiet decrement.
    """
    team = get_team(db, code)
    if team["status"] == "retired":
        raise StateError(f"team {code} is retired; restocking it serves nobody")
    added = require_count(sets, "kit sets to add", 1, 100_000)
    cleaned_reason = v.require_text(reason, "restock reason")
    new_stock = int(team["kit_sets"]) + added
    db.execute("UPDATE campus_teams SET kit_sets = ? WHERE id = ?", (new_stock, team["id"]))
    audit_row(
        db,
        actor,
        "campus_team.restock",
        "campus_team",
        int(team["id"]),
        {"code": code, "sets_added": added, "kit_sets": new_stock, "reason": cleaned_reason},
    )
    return get_team(db, code)


@mutation
def set_team_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Suspend, reactivate or retire a team, kit home before retiring."""
    team = get_team(db, code)
    target = v.require_choice(status, TEAM_STATUSES, "status")
    if target == "retired" and int(team["kits_out"]) > 0:
        raise ConflictError(
            f"team {code} still has {team['kits_out']} kit set(s) out; return them before retiring"
        )
    move_status(db, actor, "campus_teams", "campus_team", "team", team, target, _TEAM_TRANSITIONS)
    return get_team(db, code)
