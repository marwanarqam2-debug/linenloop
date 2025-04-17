"""Readiness reporting: one scored snapshot across the whole round.

Five dimensions, each a numerator over a denominator stated on the
snapshot line so the score can be re-derived rather than trusted:
contract coverage (active units with an active contract), kit fill
(issued against required on live deployments), uniform currency
(open issues not yet overdue), decon clearance (cleared against
processed pieces), and stockpile fill (on-hand against target,
capped per line so overstocking one item cannot mask another's
gap). A dimension with nothing to measure scores full -- no open
issues is not a readiness failure -- and the overall score is the
weighted mean, rounded once. Publishing is segregated from
generation, as with settlements.
"""

from __future__ import annotations

from typing import cast

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.defence_common import (
    audit,
    create_row,
    date_text,
    fetch_coded,
    insert_child_row,
    parse_day,
    ratio_bps,
    round_div,
    stamp,
)
from linenloop.defence_issues import overdue_issues
from linenloop.errors import StateError

_SELECT = "SELECT x.* FROM defence_readiness x"
# Dimension weights sum to 100; coverage and kit fill dominate
# because a unit without a contract or pieces cannot deploy at all.
_WEIGHTS = {
    "contract_coverage": 25,
    "kit_fill": 25,
    "uniform_currency": 20,
    "decon_clearance": 10,
    "stockpile_fill": 20,
}
READY_BPS = 8000


def _count(db: Database, sql: str, params: tuple[object, ...] = ()) -> int:
    row = db.query_one(sql, params)
    return int(row["n"]) if row and row["n"] is not None else 0


def _dimensions(db: Database, as_of: str) -> list[tuple[str, int, int]]:
    active_units = _count(db, "SELECT COUNT(*) AS n FROM defence_units WHERE status = 'active'")
    covered = _count(
        db,
        "SELECT COUNT(*) AS n FROM defence_units u WHERE u.status = 'active'"
        " AND EXISTS (SELECT 1 FROM defence_contracts c"
        " WHERE c.unit_id = u.id AND c.status = 'active')",
    )
    kit_required = _count(
        db,
        "SELECT COALESCE(SUM(required_pieces),0) AS n FROM defence_deployments"
        " WHERE status IN ('issued','deployed','returning')",
    )
    kit_issued = _count(
        db,
        "SELECT COALESCE(SUM(issued_pieces),0) AS n FROM defence_deployments"
        " WHERE status IN ('issued','deployed','returning')",
    )
    open_issues = _count(db, "SELECT COUNT(*) AS n FROM defence_issues WHERE status = 'issued'")
    overdue = _count(
        db,
        "SELECT COUNT(*) AS n FROM defence_issues WHERE status = 'issued' AND due_on < ?",
        (as_of,),
    )
    decon_processed = _count(
        db,
        "SELECT COALESCE(SUM(pieces),0) AS n FROM defence_decon_batches"
        " WHERE status IN ('cleared','failed')",
    )
    decon_cleared = _count(
        db,
        "SELECT COALESCE(SUM(cleared),0) AS n FROM defence_decon_batches"
        " WHERE status IN ('cleared','failed')",
    )
    stock_target = _count(
        db, "SELECT COALESCE(SUM(target_pieces),0) AS n FROM defence_stockpile_lines"
    )
    stock_filled = _count(
        db,
        "SELECT COALESCE(SUM(MIN(on_hand, target_pieces)),0) AS n FROM defence_stockpile_lines",
    )
    return [
        ("contract_coverage", covered, active_units),
        ("kit_fill", kit_issued, kit_required),
        ("uniform_currency", open_issues - overdue, open_issues),
        ("decon_clearance", decon_cleared, decon_processed),
        ("stockpile_fill", stock_filled, stock_target),
    ]


def _score(numerator: int, denominator: int) -> int:
    """Basis points; an empty dimension is full, not zero."""
    if denominator <= 0:
        return 10_000
    return ratio_bps(min(numerator, denominator), denominator)


@mutation
def generate_readiness(db: Database, actor: str, code: str, as_of: str) -> Row:
    """Generate a readiness snapshot as of a stated day."""
    code = v.require_code(code, "readiness code")
    day = parse_day(as_of, "as of")
    dimensions = _dimensions(db, date_text(day))
    scores = {name: _score(num, den) for name, num, den in dimensions}
    overall = round_div(sum(scores[name] * _WEIGHTS[name] for name in _WEIGHTS), 100)
    readiness_id = create_row(
        db,
        actor,
        "defence_readiness",
        "defence_readiness",
        "readiness snapshot",
        {
            "code": code,
            "as_of": date_text(day),
            "overall_bps": overall,
            "status": "draft",
            "generated_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "overall_bps": overall},
    )
    for name, numerator, denominator in dimensions:
        insert_child_row(
            db,
            "defence_readiness_lines",
            {
                "readiness_id": readiness_id,
                "dimension": name,
                "numerator": numerator,
                "denominator": denominator,
                "score_bps": scores[name],
                "weight": _WEIGHTS[name],
            },
        )
    return get_readiness(db, code)


def get_readiness(db: Database, code: str) -> Row:
    readiness = fetch_coded(db, _SELECT, code, "readiness snapshot")
    readiness["lines"] = db.query(
        "SELECT * FROM defence_readiness_lines WHERE readiness_id = ? ORDER BY dimension",
        (readiness["id"],),
    )
    readiness["ready"] = int(readiness["overall_bps"]) >= READY_BPS
    readiness["has_issues"] = not readiness["ready"]
    return readiness


@mutation
def publish_readiness(db: Database, actor: str, code: str, on: str) -> Row:
    """Publish a snapshot; the generator cannot publish their own."""
    readiness = fetch_coded(db, _SELECT, code, "readiness snapshot")
    if readiness["status"] != "draft":
        raise StateError(f"readiness snapshot {code} is already {readiness['status']}")
    if actor == readiness["generated_by"]:
        raise StateError(
            f"readiness snapshot {code} was generated by {actor}; publishing needs another operator"
        )
    published_on = parse_day(on, "published on")
    if published_on < parse_day(str(readiness["as_of"]), "as of"):
        raise StateError("publish date is before the snapshot date")
    db.execute(
        "UPDATE defence_readiness SET status = 'published', published_by = ?,"
        " published_on = ? WHERE id = ?",
        (actor, date_text(published_on), readiness["id"]),
    )
    audit(
        db,
        actor,
        "defence_readiness.publish",
        "defence_readiness",
        int(readiness["id"]),
        {"code": code},
    )
    return get_readiness(db, code)


def defence_overview(db: Database, as_of: str) -> dict[str, object]:
    """The operator's morning board: what needs attention today."""
    day = parse_day(as_of, "as of")
    overdue = overdue_issues(db, date_text(day))
    stock_shortfall = _count(
        db,
        "SELECT COALESCE(SUM(MAX(target_pieces - on_hand, 0)),0) AS n FROM defence_stockpile_lines",
    )
    relief_shortfall = _count(
        db,
        "SELECT COALESCE(SUM(d.needed - d.allocated),0) AS n"
        " FROM defence_relief_demands d JOIN defence_relief_ops o ON o.id = d.op_id"
        " WHERE o.status IN ('mobilising','active') AND d.needed > d.allocated",
    )
    open_decon = _count(
        db,
        "SELECT COUNT(*) AS n FROM defence_decon_batches WHERE status IN ('queued','in_process')",
    )
    live_deployments = _count(
        db,
        "SELECT COUNT(*) AS n FROM defence_deployments"
        " WHERE status IN ('issued','deployed','returning')",
    )
    reserved = _count(
        db,
        "SELECT COUNT(*) AS n FROM defence_allocations WHERE status = 'reserved'",
    )
    issues = (
        cast(int, overdue["overdue_issues"])
        + (1 if stock_shortfall else 0)
        + (1 if relief_shortfall else 0)
        + open_decon
    )
    return {
        "as_of": date_text(day),
        "live_deployments": live_deployments,
        "overdue_issues": overdue["overdue_issues"],
        "overdue_pieces": overdue["outstanding_pieces"],
        "open_decon_batches": open_decon,
        "stockpile_shortfall_pieces": stock_shortfall,
        "relief_shortfall_pieces": relief_shortfall,
        "reserved_allocations": reserved,
        "has_issues": issues > 0,
    }
