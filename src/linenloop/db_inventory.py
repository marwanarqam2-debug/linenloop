"""Database inventory: indexes, table sizes and maintenance advice."""

from __future__ import annotations

import sqlite3
from typing import Any

from linenloop.db import Database
from linenloop.db_maintenance import OPS
from linenloop.resilience_common import (
    db_bytes,
    fk_index_gaps,
    fragmentation_bps,
    pragma_int,
    table_counts,
    user_tables,
    wal_bytes,
)


def index_inventory(db: Database) -> list[dict[str, Any]]:
    """Every index with its table, columns and uniqueness."""
    rows = db.query(
        "SELECT name, tbl_name, sql FROM sqlite_master WHERE type = 'index' ORDER BY tbl_name, name"
    )
    inventory: list[dict[str, Any]] = []
    for row in rows:
        name = str(row["name"])
        columns = [str(info["name"]) for info in db.query(f"PRAGMA index_info({name})")]
        listed = db.query(f"PRAGMA index_list({row['tbl_name']})")
        unique = any(str(entry["name"]) == name and int(entry["unique"]) for entry in listed)
        inventory.append(
            {
                "name": name,
                "table": row["tbl_name"],
                "columns": columns,
                "unique": unique,
                "origin": "auto" if row["sql"] is None else "explicit",
            }
        )
    return inventory


def redundant_indexes(db: Database) -> list[dict[str, Any]]:
    """Indexes made redundant by another index on the same table.

    An index is redundant when another index's column list starts
    with its whole column list (a prefix index serves every query the
    shorter one does), or duplicates it exactly. Unique indexes are
    never called redundant: they enforce a constraint, not just a
    lookup path, and dropping one changes what writes are legal.
    """
    inventory = index_inventory(db)
    redundant: list[dict[str, Any]] = []
    for candidate in inventory:
        if candidate["unique"]:
            continue
        for other in inventory:
            if other["name"] == candidate["name"] or other["table"] != candidate["table"]:
                continue
            columns: list[str] = candidate["columns"]
            other_columns: list[str] = other["columns"]
            if other_columns[: len(columns)] != columns:
                continue
            if len(other_columns) == len(columns) and other["name"] > candidate["name"]:
                # Exact duplicates: flag only the later name, once.
                continue
            redundant.append(
                {
                    "name": candidate["name"],
                    "table": candidate["table"],
                    "columns": columns,
                    "covered_by": other["name"],
                    "covered_by_columns": other_columns,
                }
            )
            break
    return redundant


def table_sizes(db: Database) -> list[dict[str, Any]]:
    """Per-table bytes via dbstat when available, else an estimate.

    The fallback spreads the logical database size across tables by
    row-count share and says so in ``method``: an estimate labelled
    as measured would send an operator hunting the wrong table.
    """
    counts = table_counts(db)
    try:
        rows = db.query("SELECT name, SUM(pgsize) AS bytes FROM dbstat GROUP BY name")
    except sqlite3.Error:
        rows = []
    measured = {str(row["name"]): int(row["bytes"] or 0) for row in rows}
    total_rows = sum(counts.values())
    total_bytes = db_bytes(db)
    sizes: list[dict[str, Any]] = []
    for name in user_tables(db):
        if name in measured:
            sizes.append(
                {"table": name, "rows": counts[name], "bytes": measured[name], "method": "dbstat"}
            )
        else:
            estimate = total_bytes * counts[name] // total_rows if total_rows else 0
            sizes.append(
                {
                    "table": name,
                    "rows": counts[name],
                    "bytes": estimate,
                    "method": "row_share_estimate",
                }
            )
    return sorted(sizes, key=lambda entry: (-int(entry["bytes"]), str(entry["table"])))


def recommendations(db: Database) -> list[dict[str, Any]]:
    """Actionable maintenance advice, each with its evidence number."""
    advice: list[dict[str, Any]] = []
    fragmentation = fragmentation_bps(db)
    if fragmentation >= 2000:
        advice.append(
            {
                "kind": "vacuum",
                "severity": "warn",
                "fragmentation_bps": fragmentation,
                "detail": "freelist is over 20% of pages; vacuum to reclaim space",
            }
        )
    elif fragmentation >= 500:
        advice.append(
            {
                "kind": "vacuum",
                "severity": "info",
                "fragmentation_bps": fragmentation,
                "detail": "freelist is over 5% of pages; vacuum at the next window",
            }
        )
    wal = wal_bytes(db)
    if wal > 16 * 1024 * 1024:
        advice.append(
            {
                "kind": "checkpoint",
                "severity": "warn",
                "wal_bytes": wal,
                "detail": "WAL sidecar is over 16 MiB; checkpoint (truncate)",
            }
        )
    gaps = fk_index_gaps(db)
    if gaps:
        advice.append(
            {
                "kind": "index",
                "severity": "warn",
                "gaps": len(gaps),
                "detail": "foreign-key columns without a leading index: "
                + ", ".join(f"{gap['table']}.{gap['column']}" for gap in gaps[:10]),
            }
        )
    redundant = redundant_indexes(db)
    if redundant:
        advice.append(
            {
                "kind": "drop_index",
                "severity": "info",
                "indexes": len(redundant),
                "detail": "redundant indexes slow writes: "
                + ", ".join(str(entry["name"]) for entry in redundant[:10]),
            }
        )
    has_stats = db.query_one(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'sqlite_stat1'"
    )
    if has_stats is None:
        advice.append(
            {"kind": "analyse", "severity": "info", "detail": "no planner statistics; run analyse"}
        )
    if not advice:
        advice.append({"kind": "none", "severity": "ok", "detail": "no maintenance recommended"})
    return advice


def maintenance_summary(db: Database) -> dict[str, Any]:
    """One-screen maintenance state: sizes, fragmentation, last ops."""
    last_ops: dict[str, Any] = {}
    for op in OPS:
        row = db.query_one(
            "SELECT code, ran_at FROM maintenance_runs WHERE op = ?"
            " ORDER BY ran_at DESC, id DESC LIMIT 1",
            (op,),
        )
        last_ops[op] = {"code": row["code"], "ran_at": row["ran_at"]} if row else None
    return {
        "db_bytes": db_bytes(db),
        "wal_bytes": wal_bytes(db),
        "page_count": pragma_int(db, "page_count"),
        "page_size": pragma_int(db, "page_size"),
        "freelist_count": pragma_int(db, "freelist_count"),
        "fragmentation_bps": fragmentation_bps(db),
        "tables": len(user_tables(db)),
        "total_rows": sum(table_counts(db).values()),
        "last_ops": last_ops,
    }
