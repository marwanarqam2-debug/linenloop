"""Locker collection rounds: soiled out, clean in, counted both ways.

A round visits lockers at one site on a stated date. Each line is
one locker and one kind of work -- collect soiled, deliver clean,
or inspect -- with planned pieces. Kind must match compartment:
soiled is collected from soiled/mixed compartments, clean is
delivered to clean/mixed, and a mismatch is refused rather than
recorded as done. Completing a line states the actual count, so
variance is measured, never assumed zero. A round completes only
when every line is done or skipped with a reason.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop import workwear_common as w
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.locker_banks import get_locker
from linenloop.records import (
    check_transition,
    ensure_new_code,
    fetch_by_code,
    list_select,
)

ROUND_STATUSES = ("planned", "in_progress", "completed", "cancelled")
LINE_KINDS = ("collect_soiled", "deliver_clean", "inspect")
LINE_STATUSES = ("pending", "done", "skipped")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("in_progress", "cancelled"),
    "in_progress": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
_KIND_COMPARTMENTS = {
    "collect_soiled": ("soiled", "mixed"),
    "deliver_clean": ("clean", "mixed"),
    "inspect": ("clean", "soiled", "personal", "mixed"),
}

_SELECT = (
    "SELECT r.*, cu.code AS customer_code, s.code AS site_code,"
    " st.code AS collector_code FROM collection_rounds r"
    " JOIN customers cu ON cu.id = r.customer_id"
    " JOIN customer_sites s ON s.id = r.site_id"
    " LEFT JOIN staff st ON st.id = r.collector_staff_id"
)
_LINE_SELECT = (
    "SELECT rl.*, l.code AS locker_code, l.compartment_kind,"
    " l.capacity_pieces, wr.code AS wearer_code"
    " FROM collection_round_lines rl"
    " JOIN lockers l ON l.id = rl.locker_id"
    " LEFT JOIN locker_assignments la"
    "   ON la.locker_id = l.id AND la.status = 'active'"
    " LEFT JOIN wearers wr ON wr.id = la.wearer_id"
)


def _lines(db: Database, round_id: int) -> list[Row]:
    rows = db.query(_LINE_SELECT + " WHERE rl.round_id = ? ORDER BY l.code, rl.kind", (round_id,))
    for row in rows:
        actual = row["actual_pieces"]
        row["variance"] = int(actual) - int(row["planned_pieces"]) if actual is not None else None
    return rows


@mutation
def create_round(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    site_code: str,
    scheduled_on: str,
    collector_code: str | None = None,
) -> Row:
    code = v.require_code(code)
    ensure_new_code(db, "collection_rounds", code, "collection round")
    customer = w.active_customer(db, customer_code)
    site = w.active_site(db, customer_code, site_code)
    collector = w.optional_staff(db, collector_code, "collector")
    scheduled = w.parse_day(scheduled_on, "scheduled date")
    cursor = db.execute(
        "INSERT INTO collection_rounds (code, customer_id, site_id,"
        " collector_staff_id, scheduled_on, created_by, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            customer["id"],
            site["id"],
            collector["id"] if collector else None,
            scheduled.isoformat(),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "collection_round.create",
        "collection_round",
        int(cursor.lastrowid or 0),
        {"code": code, "customer": customer_code, "site": site_code},
    )
    return get_round(db, code)


def get_round(db: Database, code: str) -> Row:
    round_row = fetch_by_code(
        db, _SELECT + " WHERE r.code = ?", code, "collection round", "round code"
    )
    lines = _lines(db, int(round_row["id"]))
    round_row["lines"] = lines
    round_row["planned_pieces"] = sum(int(line["planned_pieces"]) for line in lines)
    round_row["actual_pieces"] = sum(
        int(line["actual_pieces"]) for line in lines if line["actual_pieces"] is not None
    )
    done = sum(1 for line in lines if line["status"] == "done")
    round_row["lines_done"] = done
    round_row["lines_total"] = len(lines)
    round_row["completion_bps"] = w.bps_of(done, len(lines)) if lines else None
    return round_row


def list_rounds(
    db: Database,
    customer_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, ROUND_STATUSES)
    return list_select(
        db, _SELECT, "r.code", limit, ("cu.code", customer_code), ("r.status", status)
    )


@mutation
def add_round_line(
    db: Database,
    actor: str,
    code: str,
    locker_code: str,
    kind: str,
    planned_pieces: int,
) -> Row:
    """Plan one locker visit; kind must fit the compartment."""
    round_row = get_round(db, code)
    if round_row["status"] not in ("planned", "in_progress"):
        raise StateError(f"round {code} is {round_row['status']}; lines are closed")
    locker = get_locker(db, locker_code)
    if locker["customer_code"] != round_row["customer_code"] or (
        locker["site_code"] != round_row["site_code"]
    ):
        raise StateError(
            f"locker {locker_code} is at {locker['customer_code']}/"
            f"{locker['site_code']}, round {code} is at"
            f" {round_row['customer_code']}/{round_row['site_code']}"
        )
    if locker["status"] in ("out_of_service", "retired"):
        raise StateError(f"locker {locker_code} is {locker['status']}")
    kind = v.require_choice(kind, LINE_KINDS, "line kind")
    if locker["compartment_kind"] not in _KIND_COMPARTMENTS[kind]:
        raise StateError(f"{kind} does not belong in a {locker['compartment_kind']} compartment")
    planned = w.require_count(planned_pieces, "planned pieces", 0, 10000)
    if kind == "inspect" and planned != 0:
        raise ValidationError("an inspect line plans zero pieces")
    if kind != "inspect" and planned == 0:
        raise ValidationError(f"a {kind} line must plan at least one piece")
    if planned > int(locker["capacity_pieces"]) and kind == "deliver_clean":
        raise StateError(
            f"planned {planned} pieces exceeds locker {locker_code}"
            f" capacity {locker['capacity_pieces']}"
        )
    clash = db.query_one(
        "SELECT id FROM collection_round_lines WHERE round_id = ? AND locker_id = ? AND kind = ?",
        (round_row["id"], locker["id"], kind),
    )
    if clash is not None:
        raise ConflictError(f"round {code} already has a {kind} line for {locker_code}")
    cursor = db.execute(
        "INSERT INTO collection_round_lines (round_id, locker_id, kind,"
        " planned_pieces) VALUES (?, ?, ?, ?)",
        (round_row["id"], locker["id"], kind, planned),
    )
    db.audit(
        actor,
        "collection_round.line",
        "collection_round",
        int(round_row["id"]),
        {"code": code, "locker": locker_code, "kind": kind, "planned": planned},
    )
    _ = cursor
    return get_round(db, code)


@mutation
def complete_round_line(
    db: Database,
    actor: str,
    code: str,
    locker_code: str,
    kind: str,
    actual_pieces: int | None = None,
    skipped_reason: str = "",
) -> Row:
    """Record what actually happened at one locker.

    Done requires the actual count (zero is a real answer, stated);
    skipped requires a reason and no count. The first completed
    line moves the round to in_progress.
    """
    round_row = get_round(db, code)
    if round_row["status"] not in ("planned", "in_progress"):
        raise StateError(f"round {code} is {round_row['status']}")
    locker = get_locker(db, locker_code)
    kind = v.require_choice(kind, LINE_KINDS, "line kind")
    line = db.query_one(
        "SELECT * FROM collection_round_lines WHERE round_id = ? AND locker_id = ? AND kind = ?",
        (round_row["id"], locker["id"], kind),
    )
    if line is None:
        raise StateError(f"round {code} has no {kind} line for {locker_code}")
    if line["status"] != "pending":
        raise StateError(f"line for {locker_code} is already {line['status']}")
    skipped_reason = v.optional_text(skipped_reason, "skipped reason")
    if skipped_reason:
        if actual_pieces is not None:
            raise ValidationError("a skipped line has no actual count")
        db.execute(
            "UPDATE collection_round_lines SET status = 'skipped', note = ? WHERE id = ?",
            (skipped_reason, line["id"]),
        )
        outcome = "skipped"
    else:
        if actual_pieces is None:
            raise ValidationError("a done line must state the actual pieces")
        actual = w.require_count(actual_pieces, "actual pieces", 0, 10000)
        if kind == "deliver_clean" and actual > int(locker["capacity_pieces"]):
            raise StateError(
                f"delivered {actual} pieces exceeds locker {locker_code}"
                f" capacity {locker['capacity_pieces']}"
            )
        db.execute(
            "UPDATE collection_round_lines SET status = 'done', actual_pieces = ? WHERE id = ?",
            (actual, line["id"]),
        )
        outcome = "done"
    if round_row["status"] == "planned":
        db.execute(
            "UPDATE collection_rounds SET status = 'in_progress' WHERE id = ?",
            (round_row["id"],),
        )
    db.audit(
        actor,
        "collection_round.line_complete",
        "collection_round",
        int(round_row["id"]),
        {"code": code, "locker": locker_code, "kind": kind, "outcome": outcome},
    )
    return get_round(db, code)


@mutation
def set_round_status(
    db: Database,
    actor: str,
    code: str,
    status: str,
    completed_on: str | None = None,
    reason: str = "",
) -> Row:
    """Start, complete or cancel a round.

    Completion requires every line settled and states its date;
    cancelling states a reason. An empty round cannot complete --
    there was nothing to do, which is a planning error to surface.
    """
    status = v.require_choice(status, ROUND_STATUSES, "status")
    round_row = get_round(db, code)
    check_transition(str(round_row["status"]), status, _TRANSITIONS, "round", code)
    reason = v.optional_text(reason, "reason")
    completed: str | None = None
    if status == "completed":
        if not round_row["lines"]:
            raise StateError(f"round {code} has no lines; nothing to complete")
        pending = [line for line in round_row["lines"] if line["status"] == "pending"]
        if pending:
            raise StateError(
                f"round {code} has {len(pending)} pending line(s); complete or skip them first"
            )
        if completed_on is None:
            raise StateError("completing a round needs a stated date")
        completed = w.parse_day(completed_on, "completed date").isoformat()
    elif status == "cancelled" and not reason:
        raise ValidationError("cancelling a round must state a reason")
    elif completed_on is not None:
        raise ValidationError("a completion date only applies when completing")
    db.execute(
        "UPDATE collection_rounds SET status = ?, completed_on = ? WHERE id = ?",
        (status, completed, round_row["id"]),
    )
    db.audit(
        actor,
        "collection_round.status",
        "collection_round",
        int(round_row["id"]),
        {"code": code, "from": round_row["status"], "to": status, "reason": reason},
    )
    return get_round(db, code)
