"""Towel pool counts: physical stock against the book.

Exchanges keep the book; a count checks it. The counter records
clean, in-use and soiled pieces as found, with the book figures
frozen beside them. A second person approves: a shortfall becomes
loss on the record, a surplus grows the allocation as found stock,
and either way the pool columns are set to what is actually there.
Rejecting a count leaves the book untouched and says why.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError, ValidationError
from linenloop.hospitality_common import derived_code, move_status, require_count
from linenloop.records import fetch_by_code, list_select
from linenloop.towel_programmes import get_programme, pool_row

COUNT_STATUSES = ("recorded", "approved", "rejected")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("approved", "rejected"),
    "approved": (),
    "rejected": (),
}

_SELECT = (
    "SELECT tc.*, tp.code AS programme_code, i.code AS item_code"
    " FROM towel_counts tc JOIN towel_programmes tp ON tp.id = tc.programme_id"
    " JOIN items i ON i.id = tc.item_id"
)


@mutation
def record_count(
    db: Database,
    actor: str,
    programme_code: str,
    item_code: str,
    counted_on: str,
    counted_clean: int,
    counted_in_use: int,
    counted_soiled: int,
    reason: str = "",
) -> Row:
    programme = get_programme(db, programme_code)
    if programme["status"] == "ended":
        raise StateError(f"programme {programme_code} has ended")
    pool = pool_row(db, int(programme["id"]), item_code)
    for value, field in (
        (counted_clean, "counted clean"),
        (counted_in_use, "counted in use"),
        (counted_soiled, "counted soiled"),
    ):
        require_count(value, field, 0, 1000000)
    on = v.parse_date(counted_on, "counted on")
    book_total = int(pool["clean_on_hand"]) + int(pool["in_use"]) + int(pool["soiled_awaiting"])
    counted_total = counted_clean + counted_in_use + counted_soiled
    variance = counted_total - book_total
    if variance != 0 and not reason.strip():
        raise ValidationError("a count that disagrees with the book needs a reason")
    open_count = db.query_one(
        "SELECT code FROM towel_counts WHERE programme_id = ? AND item_id = ?"
        " AND status = 'recorded'",
        (programme["id"], pool["item_id"]),
    )
    if open_count:
        raise StateError(f"count {open_count['code']} is still undecided for {item_code}")
    code = derived_code(db, "towel_counts", "CNT")
    cursor = db.execute(
        "INSERT INTO towel_counts (code, programme_id, item_id, counted_on,"
        " counted_clean, counted_in_use, counted_soiled, book_clean, book_in_use,"
        " book_soiled, variance_pieces, recorded_by, reason, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            programme["id"],
            pool["item_id"],
            on.isoformat(),
            counted_clean,
            counted_in_use,
            counted_soiled,
            pool["clean_on_hand"],
            pool["in_use"],
            pool["soiled_awaiting"],
            variance,
            actor,
            v.optional_text(reason, "reason"),
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "towel_count.record",
        "towel_count",
        int(cursor.lastrowid or 0),
        {"code": code, "programme": programme_code, "item": item_code, "variance_pieces": variance},
    )
    return get_count(db, code)


def get_count(db: Database, code: str) -> Row:
    return fetch_by_code(db, _SELECT + " WHERE tc.code = ?", code, "towel count")


def list_counts(
    db: Database, programme_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    status = v.check_listing(limit, status, COUNT_STATUSES)
    return list_select(
        db,
        _SELECT,
        "tc.counted_on, tc.code",
        limit,
        ("tp.code", programme_code),
        ("tc.status", status),
    )


@mutation
def decide_count(db: Database, actor: str, code: str, approve: bool, reason: str = "") -> Row:
    count = get_count(db, code)
    if actor == str(count["recorded_by"]):
        raise StateError(f"count {code} was recorded by {actor}; deciding needs a second person")
    target = "approved" if approve else "rejected"
    if not approve and not reason.strip():
        raise ValidationError("rejecting a count needs a reason")
    programme = get_programme(db, str(count["programme_code"]))
    pool = pool_row(db, int(programme["id"]), str(count["item_code"]))
    # The book may have moved since the count; approving stale
    # figures would overwrite live exchanges, so refuse and recount.
    if approve and (
        int(pool["clean_on_hand"]) != int(count["book_clean"])
        or int(pool["in_use"]) != int(count["book_in_use"])
        or int(pool["soiled_awaiting"]) != int(count["book_soiled"])
    ):
        raise StateError(
            f"pool for {count['item_code']} moved since count {code}; recount before approving"
        )
    move_status(
        db,
        actor,
        "towel_counts",
        "towel_count",
        count,
        code,
        target,
        _TRANSITIONS,
        extra={"decided_by": actor, "reason": v.optional_text(reason, "reason") or count["reason"]},
    )
    if approve:
        variance = int(count["variance_pieces"])
        if variance < 0:
            db.execute(
                "UPDATE towel_pool_items SET clean_on_hand = ?, in_use = ?,"
                " soiled_awaiting = ?, lost_total = lost_total + ? WHERE id = ?",
                (
                    count["counted_clean"],
                    count["counted_in_use"],
                    count["counted_soiled"],
                    -variance,
                    pool["id"],
                ),
            )
        elif variance > 0:
            db.execute(
                "UPDATE towel_pool_items SET clean_on_hand = ?, in_use = ?,"
                " soiled_awaiting = ?, allocated_qty = allocated_qty + ? WHERE id = ?",
                (
                    count["counted_clean"],
                    count["counted_in_use"],
                    count["counted_soiled"],
                    variance,
                    pool["id"],
                ),
            )
        else:
            db.execute(
                "UPDATE towel_pool_items SET clean_on_hand = ?, in_use = ?,"
                " soiled_awaiting = ? WHERE id = ?",
                (
                    count["counted_clean"],
                    count["counted_in_use"],
                    count["counted_soiled"],
                    pool["id"],
                ),
            )
    return get_count(db, code)


def count_summary(db: Database, programme_code: str) -> dict[str, object]:
    """Decided-count variance history for one programme."""
    get_programme(db, programme_code)
    rows = db.query(
        "SELECT tc.status, COUNT(*) AS counts, SUM(tc.variance_pieces) AS variance"
        " FROM towel_counts tc JOIN towel_programmes tp ON tp.id = tc.programme_id"
        " WHERE tp.code = ? GROUP BY tc.status ORDER BY tc.status",
        (programme_code,),
    )
    return {
        "programme_code": programme_code,
        "by_status": rows,
        "approved_variance_pieces": sum(
            int(row["variance"]) for row in rows if row["status"] == "approved"
        ),
        "undecided": sum(int(row["counts"]) for row in rows if row["status"] == "recorded"),
    }
