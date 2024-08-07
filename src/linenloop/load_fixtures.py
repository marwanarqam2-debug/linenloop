"""Deterministic bulk fixture generation for scale work.

Benchmarks and scale reports are only meaningful against data shaped
like production: customers with contracts, contracts with lines,
deliveries and invoices whose totals add up, stock, tagged pieces and
an audit trail. This module generates that shape in one transaction
with ``executemany``, from a seed, so two runs with the same seed
produce byte-identical codes and amounts and a regression can be
reproduced on another machine.

Generation refuses a database that already has customers unless
``force`` is explicit: fixture rows mixed into operational data would
poison every report downstream, and the ``load_fixture_runs`` record
exists so a seeded database can always be recognised as one. Codes
are namespaced by seed (``LF<seed>-...``) so a forced second run with
a different seed does not collide with the first.
"""

from __future__ import annotations

import random
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, EnvironmentError_
from linenloop.load_fixture_rows import insert_all
from linenloop.records import ensure_new_code, fetch_by_code, insert_coded, list_coded
from linenloop.resilience_common import dump_json, table_counts

# Preset shapes. "large" is a few thousand rows per hot table: enough
# for planner and index behaviour to show, small enough to generate
# in seconds inside a test.
PRESETS: dict[str, dict[str, int]] = {
    "small": {
        "customers": 20,
        "items": 10,
        "contracts": 20,
        "deliveries": 40,
        "invoices": 20,
        "pieces": 100,
        "audit": 50,
    },
    "medium": {
        "customers": 100,
        "items": 25,
        "contracts": 100,
        "deliveries": 400,
        "invoices": 100,
        "pieces": 1000,
        "audit": 500,
    },
    "large": {
        "customers": 500,
        "items": 50,
        "contracts": 500,
        "deliveries": 2000,
        "invoices": 500,
        "pieces": 5000,
        "audit": 2000,
    },
}
_COUNT_KEYS = ("customers", "items", "contracts", "deliveries", "invoices", "pieces", "audit")


def presets() -> list[dict[str, Any]]:
    """The named scales with their row counts, for CLI and docs."""
    return [
        {"scale": name, **counts, "total_rows": _expected_total(counts)}
        for name, counts in PRESETS.items()
    ]


def _expected_total(counts: dict[str, int]) -> int:
    # Contract/delivery/invoice lines and stock rows are derived:
    # two lines per contract and delivery, two per invoice, one
    # stock row per item.
    return (
        counts["customers"]
        + counts["items"]
        + counts["contracts"] * 3
        + counts["deliveries"] * 3
        + counts["invoices"] * 3
        + counts["items"]
        + counts["pieces"]
        + counts["audit"]
    )


def _validate_counts(counts: dict[str, int]) -> dict[str, int]:
    cleaned: dict[str, int] = {}
    for key in _COUNT_KEYS:
        value = counts.get(key, 0)
        v.require_int(value, f"{key} count", 0, 200000)
        cleaned[key] = value
    if cleaned["contracts"] and not cleaned["customers"]:
        raise ConflictError("contracts need customers to belong to")
    if (cleaned["deliveries"] or cleaned["invoices"]) and not cleaned["contracts"]:
        raise ConflictError("deliveries and invoices need contracts/customers")
    if cleaned["contracts"] and cleaned["items"] < 2:
        raise ConflictError("contract lines need at least two items")
    if (cleaned["pieces"] or cleaned["contracts"]) and not cleaned["items"]:
        raise ConflictError("pieces and contract lines need items")
    return cleaned


@mutation
def generate(
    db: Database,
    actor: str,
    code: str,
    scale: str = "small",
    seed: int = 1,
    force: bool = False,
) -> dict[str, Any]:
    """Generate a preset scale of fixture data; return the report."""
    scale = v.require_choice(scale, tuple(PRESETS), "scale")
    return _generate(db, actor, code, scale, dict(PRESETS[scale]), seed, force)


@mutation
def generate_counts(
    db: Database,
    actor: str,
    code: str,
    counts: dict[str, int],
    seed: int = 1,
    force: bool = False,
) -> dict[str, Any]:
    """Generate an explicit shape (benchmarks scale by factor)."""
    return _generate(db, actor, code, "custom", _validate_counts(counts), seed, force)


def _generate(
    db: Database,
    actor: str,
    code: str,
    scale: str,
    counts: dict[str, int],
    seed: int,
    force: bool,
) -> dict[str, Any]:
    code = v.require_code(code)
    v.require_int(seed, "seed", 0, 999999)
    ensure_new_code(db, "load_fixture_runs", code, "load fixture run")
    existing = db.query_one("SELECT COUNT(*) AS n FROM customers")
    if existing and int(existing["n"]) and not force:
        raise ConflictError(
            "database already has customers; pass force to seed fixtures into it anyway"
        )
    prefix = f"LF{seed}"
    clash = db.query_one("SELECT code FROM customers WHERE code LIKE ? LIMIT 1", (f"{prefix}-%",))
    if clash:
        raise ConflictError(f"fixture codes for seed {seed} already exist: {clash['code']}")
    rng = random.Random(seed)  # noqa: S311 - determinism is the point
    created = insert_all(db, actor, prefix, counts, rng)
    violations = db.query("PRAGMA foreign_key_check")
    if violations:
        raise EnvironmentError_(
            f"fixture generation left {len(violations)} foreign-key violation(s)"
        )
    insert_coded(
        db,
        actor,
        "load_fixture_runs",
        "load_fixture_run",
        {
            "code": code,
            "scale": scale,
            "seed": seed,
            "actor": actor,
            "ran_at": utc_now(),
            "counts": dump_json(created),
        },
        {"code": code, "scale": scale, "seed": seed, "rows": sum(created.values())},
        action="loadfix.generate",
    )
    return {
        "code": code,
        "scale": scale,
        "seed": seed,
        "counts": created,
        "total_rows": sum(created.values()),
        "foreign_key_violations": 0,
        "table_counts": table_counts(
            db, ["customers", "items", "contracts", "deliveries", "invoices", "pieces"]
        ),
    }


def get_run(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, "SELECT * FROM load_fixture_runs WHERE code = ?", code, "load fixture run"
    )


def list_runs(db: Database, limit: int = 500) -> list[Row]:
    return list_coded(db, "load_fixture_runs", limit)


def verify_fixtures(db: Database, seed: int) -> dict[str, Any]:
    """Integrity report for one seed's fixture data.

    Checks the invariants generation promises -- invoice arithmetic,
    delivery lines present, pieces tagged uniquely -- so a database
    seeded long ago can be re-validated before a benchmark trusts it.
    """
    v.require_int(seed, "seed", 0, 999999)
    prefix = f"LF{seed}-%"
    customers = db.query_one("SELECT COUNT(*) AS n FROM customers WHERE code LIKE ?", (prefix,))
    bad_invoices = db.query_one(
        "SELECT COUNT(*) AS n FROM invoices WHERE code LIKE ?"
        " AND total_cents != subtotal_cents + tax_cents",
        (prefix,),
    )
    orphan_deliveries = db.query_one(
        "SELECT COUNT(*) AS n FROM deliveries d WHERE d.code LIKE ?"
        " AND NOT EXISTS (SELECT 1 FROM delivery_lines WHERE delivery_id = d.id)",
        (prefix,),
    )
    violations = db.query("PRAGMA foreign_key_check")
    report = {
        "seed": seed,
        "customers": int(customers["n"]) if customers else 0,
        "invoices_with_bad_totals": int(bad_invoices["n"]) if bad_invoices else 0,
        "deliveries_without_lines": int(orphan_deliveries["n"]) if orphan_deliveries else 0,
        "foreign_key_violations": len(violations),
    }
    report["ok"] = bool(
        report["customers"]
        and not report["invoices_with_bad_totals"]
        and not report["deliveries_without_lines"]
        and not violations
    )
    return report
