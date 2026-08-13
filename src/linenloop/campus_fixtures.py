"""Fixtures: kit issued for a match, returned and priced.

A fixture is the unit of kit accountability. It is scheduled with
the sets the squad needs, issued on or before match day against
stock actually available -- sets already out for another fixture
are not available, however the stock figure reads -- and returned
with an exact accounting: returned plus lost plus damaged must
equal issued, set for set, because a shortfall nobody coded is a
loss nobody charges. Loss and damage price from the team's unit
cost and damage ratio into a charge that sits unpaid until it is
paid or waived; waiving is a second-person act against whoever
recorded the return, since forgiving a charge you just raised is
exactly the favour segregation of duties exists to prevent. Kit
lost or damaged leaves stock at return, so availability afterwards
tells the truth without a separate stock adjustment.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.campus_common import kit_charge_cents, party_code, require_count
from linenloop.campus_teams import get_team
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    require_second_person,
    stamp,
)

FIXTURE_STATUSES = ("scheduled", "issued", "returned", "cancelled")
CHARGE_STATUSES = ("none", "unpaid", "paid", "waived")
_FIXTURE_SELECT = (
    "SELECT x.*, t.code AS team_code, t.sport AS sport,"
    " i.code AS institution_code FROM campus_fixtures x"
    " JOIN campus_teams t ON t.id = x.team_id"
    " JOIN campus_institutions i ON i.id = t.institution_id"
)


@mutation
def add_fixture(
    db: Database,
    actor: str,
    code: str,
    team_code: str,
    opponent_code: str,
    fixture_on: str,
    kits_needed: int,
) -> Row:
    """Schedule a fixture and the kit sets the squad will need.

    Needing more sets than stock holds is allowed at scheduling --
    restocking before match day is a legitimate plan -- but issuing
    against stock that is not there is refused at issue time.
    """
    team = get_team(db, team_code)
    if team["status"] != "active":
        raise StateError(f"team {team_code} is {team['status']}; fixtures need an active team")
    day = v.parse_date(fixture_on, "fixture date")
    create_coded(
        db,
        actor,
        "campus_fixtures",
        "campus_fixture",
        "fixture",
        {
            "code": v.require_code(code, "fixture code"),
            "team_id": team["id"],
            "opponent_code": party_code(opponent_code, "opponent code"),
            "fixture_on": day.isoformat(),
            "kits_needed": require_count(kits_needed, "kit sets needed", 1, 100_000),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_fixture(db, code)


def get_fixture(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _FIXTURE_SELECT, code, "fixture")


def list_fixtures(
    db: Database,
    team_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, FIXTURE_STATUSES)
    team_id = int(get_team(db, team_code)["id"]) if team_code else None
    return list_select(
        db,
        _FIXTURE_SELECT,
        "x.fixture_on, x.code",
        limit,
        ("x.team_id", team_id),
        ("x.status", cleaned),
    )


@mutation
def issue_fixture(db: Database, actor: str, code: str, on: str) -> Row:
    """Issue the needed sets, no later than match day, from stock.

    Availability is stock minus sets already out, so two fixtures
    on one weekend cannot both promise the same shirts.
    """
    fixture = get_fixture(db, code)
    if fixture["status"] != "scheduled":
        raise StateError(f"fixture {code} is {fixture['status']}; only scheduled kit issues")
    day = v.parse_date(on, "issue date")
    if day.isoformat() > str(fixture["fixture_on"]):
        raise ValidationError(
            f"fixture {code} is played {fixture['fixture_on']}; kit cannot issue on {on}"
        )
    team = get_team(db, str(fixture["team_code"]))
    if team["status"] != "active":
        raise StateError(f"team {fixture['team_code']} is {team['status']}; kit stays in")
    needed = int(fixture["kits_needed"])
    if needed > int(team["kits_available"]):
        raise ConflictError(
            f"fixture {code} needs {needed} kit set(s) but team"
            f" {fixture['team_code']} has {team['kits_available']} available"
            f" ({team['kit_sets']} in stock, {team['kits_out']} already out)"
        )
    db.execute(
        "UPDATE campus_fixtures SET status = 'issued', kits_issued = ?, issued_on = ? WHERE id = ?",
        (needed, day.isoformat(), fixture["id"]),
    )
    audit_row(
        db,
        actor,
        "campus_fixture.issue",
        "campus_fixture",
        int(fixture["id"]),
        {"code": code, "kits_issued": needed, "issued_on": day.isoformat()},
    )
    return get_fixture(db, code)


@mutation
def return_fixture(
    db: Database,
    actor: str,
    code: str,
    returned: int,
    lost: int,
    damaged: int,
    on: str,
) -> Row:
    """Take kit back with an exact accounting and price the shortfall.

    Returned, lost and damaged must sum to issued. Lost and damaged
    sets leave stock here -- damaged sets go for repair or disposal,
    not back on the shelf -- and any charge raised sits unpaid
    until settled, never netted silently against anything.
    """
    fixture = get_fixture(db, code)
    if fixture["status"] != "issued":
        raise StateError(f"fixture {code} is {fixture['status']}; only issued kit returns")
    day = v.parse_date(on, "return date")
    if day.isoformat() < str(fixture["issued_on"]):
        raise ValidationError(
            f"fixture {code} issued {fixture['issued_on']}; it cannot return on {on}"
        )
    back = require_count(returned, "returned kit sets")
    gone = require_count(lost, "lost kit sets")
    hurt = require_count(damaged, "damaged kit sets")
    issued = int(fixture["kits_issued"])
    if back + gone + hurt != issued:
        raise ValidationError(
            f"fixture {code} issued {issued} set(s); returned {back} + lost"
            f" {gone} + damaged {hurt} does not account for them"
        )
    team = get_team(db, str(fixture["team_code"]))
    charge = kit_charge_cents(gone, hurt, int(team["unit_cost_cents"]), int(team["damage_bps"]))
    db.execute(
        "UPDATE campus_fixtures SET status = 'returned', kits_returned = ?,"
        " kits_lost = ?, kits_damaged = ?, charge_cents = ?,"
        " charge_status = ?, returned_on = ?, returned_by = ? WHERE id = ?",
        (
            back,
            gone,
            hurt,
            charge,
            "unpaid" if charge > 0 else "none",
            day.isoformat(),
            actor,
            fixture["id"],
        ),
    )
    if gone + hurt > 0:
        db.execute(
            "UPDATE campus_teams SET kit_sets = kit_sets - ? WHERE id = ?",
            (gone + hurt, team["id"]),
        )
    audit_row(
        db,
        actor,
        "campus_fixture.return",
        "campus_fixture",
        int(fixture["id"]),
        {
            "code": code,
            "kits_returned": back,
            "kits_lost": gone,
            "kits_damaged": hurt,
            "charge_cents": charge,
        },
    )
    return get_fixture(db, code)


@mutation
def settle_fixture(db: Database, actor: str, code: str, outcome: str, on: str) -> Row:
    """Pay or waive a fixture's kit charge, dated and audited.

    Waiving needs a second person against whoever recorded the
    return; paying is bookkeeping and may be done by anyone named.
    """
    fixture = get_fixture(db, code)
    cleaned = v.require_choice(outcome, ("paid", "waived"), "settlement outcome")
    if fixture["charge_status"] != "unpaid":
        raise StateError(f"fixture {code} charge is {fixture['charge_status']}; nothing to settle")
    day = v.parse_date(on, "settlement date")
    if day.isoformat() < str(fixture["returned_on"]):
        raise ValidationError(
            f"fixture {code} returned {fixture['returned_on']}; it cannot settle on {on}"
        )
    if cleaned == "waived":
        require_second_person(actor, str(fixture["returned_by"]), f"fixture {code} charge waiver")
    db.execute(
        "UPDATE campus_fixtures SET charge_status = ?, settled_by = ?, settled_on = ? WHERE id = ?",
        (cleaned, actor, day.isoformat(), fixture["id"]),
    )
    audit_row(
        db,
        actor,
        "campus_fixture.settle",
        "campus_fixture",
        int(fixture["id"]),
        {"code": code, "outcome": cleaned, "charge_cents": fixture["charge_cents"]},
    )
    return get_fixture(db, code)


@mutation
def cancel_fixture(db: Database, actor: str, code: str) -> Row:
    """Cancel a scheduled fixture; issued kit must come back first."""
    fixture = get_fixture(db, code)
    if fixture["status"] != "scheduled":
        raise StateError(f"fixture {code} is {fixture['status']}; only scheduled fixtures cancel")
    db.execute(
        "UPDATE campus_fixtures SET status = 'cancelled' WHERE id = ?",
        (fixture["id"],),
    )
    audit_row(
        db, actor, "campus_fixture.cancel", "campus_fixture", int(fixture["id"]), {"code": code}
    )
    return get_fixture(db, code)
