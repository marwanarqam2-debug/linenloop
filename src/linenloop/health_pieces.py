"""Doctor checks for the piece register.

Kept beside :mod:`linenloop.health` so the main doctor module does
not grow with every subsystem: each domain contributes its checks
through a small function returning the same check dicts.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database


def _check(name: str, status: str, detail: str) -> dict[str, Any]:
    return {"name": name, "status": status, "detail": detail}


def piece_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    if "pieces" not in table_set:
        return checks

    def count_check(name: str, sql: str, ok: str, bad: str) -> None:
        row = db.query_one(sql)
        n = int(row["n"]) if row else 0
        checks.append(_check(name, "ok" if n == 0 else "fail", ok if n == 0 else bad.format(n=n)))

    count_check(
        "piece_wash_counts",
        "SELECT COUNT(*) AS n FROM pieces p WHERE p.wash_count <"
        " (SELECT COUNT(*) FROM piece_events e WHERE e.piece_id = p.id"
        "   AND e.event_kind = 'wash_finish')",
        "wash counts cover recorded wash finishes",
        "{n} piece(s) washed more often than their count admits",
    )
    count_check(
        "piece_locations",
        "SELECT COUNT(*) AS n FROM pieces WHERE status = 'at_customer' AND customer_id IS NULL",
        "pieces at customers name their customer",
        "{n} piece(s) at a customer without naming one",
    )
    count_check(
        "piece_retirements",
        "SELECT COUNT(*) AS n FROM pieces WHERE status = 'retired'"
        " AND (retired_on IS NULL OR retirement_reason = '')",
        "retired pieces carry a date and reason",
        "{n} retired piece(s) without date or reason",
    )
    count_check(
        "scan_import_totals",
        "SELECT COUNT(*) AS n FROM scan_imports s WHERE s.total_lines !="
        " (SELECT COUNT(*) FROM scan_lines l WHERE l.import_id = s.id)"
        " OR s.accepted + s.anomalies != s.total_lines",
        "scan import totals reconcile to their lines",
        "{n} scan import(s) do not reconcile",
    )
    count_check(
        "piece_loss_states",
        "SELECT COUNT(*) AS n FROM piece_losses l JOIN pieces p ON p.id = l.piece_id"
        " WHERE (l.status = 'declared' AND p.status != 'lost')"
        " OR (l.status = 'written_off' AND p.status != 'retired')",
        "loss records agree with piece states",
        "{n} loss record(s) disagree with the piece state",
    )
    return checks
