"""Charge runs: a total apportioned exactly across halls or teams.

A term's laundry cost lands as one total and must be split across
the halls that slept in the linen or the teams that wore the kit.
The basis states the weights -- hall bed capacity, hall occupancy,
or team squad size -- read from the estate at run creation and
stored on every line, so the split stays reproducible after
occupancy moves. Apportionment is largest remainder over exact
fractions: lines sum to the total to the cent, zero-weight targets
earn exactly zero, and ties break by target code so two operators
splitting the same total get the same lines. A run is drafted by
one person, approved by a second, and only then posted; posting
an unapproved run or approving your own are both refused, because
a charge nobody checked is an invoice waiting to be disputed. A
cancelled run keeps its lines as the record of what was not
charged, and a posted run is final -- correction is a new run.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.campus_common import CHILD_TABLES, apportion, require_cents, require_date_order
from linenloop.campus_institutions import get_institution, get_term
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    child_inserter,
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    require_second_person,
    stamp,
)

CHARGE_BASES = ("hall_capacity", "hall_occupied", "team_squad")
RUN_STATUSES = ("draft", "approved", "posted", "cancelled")
_RUN_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "cancelled"),
    "approved": ("posted", "cancelled"),
    "posted": (),
    "cancelled": (),
}
_RUN_SELECT = (
    "SELECT x.*, i.code AS institution_code, t.code AS term_code"
    " FROM campus_charge_runs x"
    " JOIN campus_institutions i ON i.id = x.institution_id"
    " LEFT JOIN campus_terms t ON t.id = x.term_id"
)
_insert_line = child_inserter(CHILD_TABLES)


def _targets(db: Database, institution_id: int, basis: str) -> list[Row]:
    """Weighted targets for a basis, in code order for tie-breaks.

    Closed halls and retired teams are excluded -- they consumed
    nothing this period -- but an open hall at zero occupancy stays
    in an occupancy split with weight zero, so its zero line is a
    stated fact rather than a missing row somebody must explain.
    """
    if basis == "team_squad":
        return db.query(
            "SELECT id, code, squad_size AS weight FROM campus_teams"
            " WHERE institution_id = ? AND status = 'active' ORDER BY code",
            (institution_id,),
        )
    column = "bed_capacity" if basis == "hall_capacity" else "occupied_beds"
    return db.query(
        f"SELECT id, code, {column} AS weight FROM campus_halls"  # noqa: S608
        " WHERE institution_id = ? AND status = 'open' ORDER BY code",
        (institution_id,),
    )


@mutation
def add_charge_run(
    db: Database,
    actor: str,
    code: str,
    institution_code: str,
    label: str,
    basis: str,
    period_start: str,
    period_end: str,
    total_cents: int,
    term_code: str = "",
) -> Row:
    """Draft a charge run and apportion its total immediately.

    Lines are written with the draft, not at approval, so the
    second person approves figures they can read. A basis whose
    weights sum to zero -- every hall empty on an occupancy split
    -- is refused rather than split equally by stealth.
    """
    institution = get_institution(db, institution_code)
    cleaned_basis = v.require_choice(basis, CHARGE_BASES, "charge basis")
    starts = v.parse_date(period_start, "period start date")
    ends = v.parse_date(period_end, "period end date")
    require_date_order(starts, ends, "period start date", "period end date")
    total = require_cents(total_cents, "charge total cents", 1)
    term_id: int | None = None
    if term_code:
        term = get_term(db, term_code)
        if int(term["institution_id"]) != int(institution["id"]):
            raise ConflictError(
                f"term {term_code} does not belong to institution {institution_code}"
            )
        term_id = int(term["id"])
    targets = _targets(db, int(institution["id"]), cleaned_basis)
    if not targets:
        raise ConflictError(
            f"institution {institution_code} has no targets for basis {cleaned_basis}"
        )
    weights = [(str(row["code"]), int(row["weight"])) for row in targets]
    amounts = dict(apportion(total, weights))
    run_id = create_coded(
        db,
        actor,
        "campus_charge_runs",
        "campus_charge_run",
        "charge run",
        {
            "code": v.require_code(code, "charge run code"),
            "institution_id": institution["id"],
            "term_id": term_id,
            "label": v.require_text(label, "charge run label"),
            "basis": cleaned_basis,
            "period_start": starts.isoformat(),
            "period_end": ends.isoformat(),
            "total_cents": total,
            "prepared_by": actor,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    target_kind = "team" if cleaned_basis == "team_squad" else "hall"
    for row in targets:
        _insert_line(
            db,
            "campus_charge_lines",
            {
                "run_id": run_id,
                "target_kind": target_kind,
                "hall_id": row["id"] if target_kind == "hall" else None,
                "team_id": row["id"] if target_kind == "team" else None,
                "target_code": row["code"],
                "weight": row["weight"],
                "amount_cents": amounts[str(row["code"])],
            },
        )
    return get_charge_run(db, code)


def get_charge_run(db: Database, code: str) -> Row:
    run = fetch_coded_row(db, _RUN_SELECT, code, "charge run")
    run["lines"] = db.query(
        "SELECT target_kind, target_code, weight, amount_cents"
        " FROM campus_charge_lines WHERE run_id = ? ORDER BY target_code",
        (run["id"],),
    )
    run["lines_total_cents"] = sum(int(line["amount_cents"]) for line in run["lines"])
    run["reconciles"] = run["lines_total_cents"] == int(run["total_cents"])
    return run


def list_charge_runs(
    db: Database,
    institution_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, RUN_STATUSES)
    institution_id: int | None = None
    if institution_code:
        institution_id = int(get_institution(db, institution_code)["id"])
    return list_select(
        db,
        _RUN_SELECT,
        "x.period_start, x.code",
        limit,
        ("x.institution_id", institution_id),
        ("x.status", cleaned),
    )


@mutation
def approve_charge_run(db: Database, actor: str, code: str, on: str) -> Row:
    """Approve a drafted run, second-person against its preparer."""
    run = get_charge_run(db, code)
    require_second_person(actor, str(run["prepared_by"]), f"charge run {code} approval")
    day = v.parse_date(on, "approval date")
    if not run["reconciles"]:
        raise StateError(f"charge run {code} lines do not reconcile to its total")
    move_status(
        db,
        actor,
        "campus_charge_runs",
        "campus_charge_run",
        "charge run",
        run,
        "approved",
        _RUN_TRANSITIONS,
        extra={"approved_by": actor, "approved_on": day.isoformat()},
    )
    return get_charge_run(db, code)


@mutation
def post_charge_run(db: Database, actor: str, code: str, on: str) -> Row:
    """Post an approved run; the posted date may not precede approval."""
    run = get_charge_run(db, code)
    day = v.parse_date(on, "posting date")
    if run["status"] == "approved" and day.isoformat() < str(run["approved_on"]):
        raise ValidationError(
            f"charge run {code} was approved {run['approved_on']}; it cannot post on {on}"
        )
    move_status(
        db,
        actor,
        "campus_charge_runs",
        "campus_charge_run",
        "charge run",
        run,
        "posted",
        _RUN_TRANSITIONS,
        extra={"posted_on": day.isoformat()},
    )
    audit_row(
        db,
        actor,
        "campus_charge_run.post",
        "campus_charge_run",
        int(run["id"]),
        {"code": code, "total_cents": run["total_cents"], "posted_on": day.isoformat()},
    )
    return get_charge_run(db, code)


@mutation
def cancel_charge_run(db: Database, actor: str, code: str) -> Row:
    """Cancel a draft or approved run; posted charges are final."""
    run = get_charge_run(db, code)
    move_status(
        db,
        actor,
        "campus_charge_runs",
        "campus_charge_run",
        "charge run",
        run,
        "cancelled",
        _RUN_TRANSITIONS,
    )
    return get_charge_run(db, code)
