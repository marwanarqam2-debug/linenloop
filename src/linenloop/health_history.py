"""Health snapshots: freezing a score so trend means something.

A live score recomputed over a moving window cannot answer "are we
getting better for this customer?" -- the window moved. Snapshots
pin period, config, components and facts, so trend compares like
with like and a disputed score can be re-read exactly as taken.
"""

from __future__ import annotations

import json
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.health_scores import compute_health, facts_json
from linenloop.records import ensure_new_code, fetch_by_code
from linenloop.success_common import resolve_scope

_SELECT = (
    "SELECT h.*, cu.code AS customer_code, c.code AS contract_code"
    " FROM health_snapshots h JOIN customers cu ON cu.id = h.customer_id"
    " LEFT JOIN contracts c ON c.id = h.contract_id"
)


@mutation
def snapshot_health(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    period_start: str,
    period_end: str,
    contract_code: str | None = None,
    config_code: str | None = None,
) -> Row:
    code = v.require_code(code, "snapshot code")
    ensure_new_code(db, "health_snapshots", code, "health snapshot")
    customer, contract = resolve_scope(db, customer_code, contract_code)
    result = compute_health(db, customer_code, period_start, period_end, contract_code, config_code)
    cursor = db.execute(
        "INSERT INTO health_snapshots"
        " (code, customer_id, contract_id, config_code, period_start, period_end,"
        "  score, band, components, facts, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            customer["id"],
            contract["id"] if contract else None,
            result["config_code"],
            result["period_start"],
            result["period_end"],
            result["score"],
            result["band"],
            json.dumps(result["components"], sort_keys=True),
            facts_json(result),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "health.snapshot",
        "health_snapshot",
        int(cursor.lastrowid or 0),
        {"code": code, "customer": customer_code, "score": result["score"], "band": result["band"]},
    )
    return get_snapshot(db, code)


def _decode(row: Row) -> Row:
    row["components"] = json.loads(str(row["components"]))
    row["facts"] = json.loads(str(row["facts"]))
    return row


def get_snapshot(db: Database, code: str) -> Row:
    return _decode(
        fetch_by_code(db, _SELECT + " WHERE h.code = ?", code, "health snapshot", "snapshot code")
    )


def list_snapshots(
    db: Database, customer_code: str | None = None, band: str | None = None, limit: int = 500
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    if band is not None:
        band = v.require_choice(
            band, ("excellent", "healthy", "watch", "at_risk", "critical"), "band"
        )
    rows = db.query(
        _SELECT + " WHERE (? IS NULL OR cu.code = ?) AND (? IS NULL OR h.band = ?)"
        " ORDER BY h.period_end DESC, h.id DESC LIMIT ?",
        (customer_code, customer_code, band, band, limit),
    )
    return [_decode(row) for row in rows]


def latest_snapshot(
    db: Database, customer_code: str, contract_code: str | None = None
) -> Row | None:
    customer, contract = resolve_scope(db, customer_code, contract_code)
    row = db.query_one(
        "SELECT code FROM health_snapshots WHERE customer_id = ?"
        " AND (? IS NULL OR contract_id = ?) ORDER BY period_end DESC, id DESC LIMIT 1",
        (
            customer["id"],
            contract["id"] if contract else None,
            contract["id"] if contract else None,
        ),
    )
    return get_snapshot(db, str(row["code"])) if row else None


def health_trend(
    db: Database, customer_code: str, contract_code: str | None = None, limit: int = 12
) -> dict[str, Any]:
    """Snapshot history oldest-first with deltas and a direction call."""
    v.require_int(limit, "limit", 2, 100)
    customer, contract = resolve_scope(db, customer_code, contract_code)
    rows = db.query(
        "SELECT code, period_start, period_end, score, band, config_code"
        " FROM health_snapshots WHERE customer_id = ?"
        " AND (? IS NULL OR contract_id = ?)"
        " ORDER BY period_end DESC, id DESC LIMIT ?",
        (
            customer["id"],
            contract["id"] if contract else None,
            contract["id"] if contract else None,
            limit,
        ),
    )
    history = list(reversed(rows))
    for index, row in enumerate(history):
        row["delta"] = int(row["score"]) - int(history[index - 1]["score"]) if index else None
    if len(history) < 2:
        direction = "insufficient_history"
        movement = None
    else:
        movement = int(history[-1]["score"]) - int(history[0]["score"])
        direction = "improving" if movement >= 5 else "declining" if movement <= -5 else "stable"
    return {
        "customer_code": customer_code,
        "contract_code": contract_code,
        "snapshots": history,
        "movement": movement,
        "direction": direction,
        "latest_score": history[-1]["score"] if history else None,
        "latest_band": history[-1]["band"] if history else None,
    }


def fleet_health(db: Database, band: str | None = None) -> list[Row]:
    """Latest snapshot per customer, worst first -- the Monday list."""
    if band is not None:
        band = v.require_choice(
            band, ("excellent", "healthy", "watch", "at_risk", "critical"), "band"
        )
    return db.query(
        "SELECT cu.code AS customer_code, cu.name AS customer_name, h.code AS snapshot_code,"
        " h.period_end, h.score, h.band FROM health_snapshots h"
        " JOIN customers cu ON cu.id = h.customer_id"
        " WHERE h.id = (SELECT id FROM health_snapshots"
        "               WHERE customer_id = h.customer_id"
        "               ORDER BY period_end DESC, id DESC LIMIT 1)"
        " AND cu.status != 'closed' AND (? IS NULL OR h.band = ?)"
        " ORDER BY h.score, cu.code",
        (band, band),
    )
