"""Bulk fixture row generation: deterministic rows for every hot table."""

from __future__ import annotations

import random
from collections.abc import Sequence
from datetime import date, timedelta
from typing import Any

from linenloop.db import Database
from linenloop.resilience_common import dump_json

_KINDS = ("hotel", "hospital", "restaurant", "care_home", "gym")
_CATEGORIES = ("sheet", "towel", "duvet", "gown", "tablecloth")
_BASE_DATE = date(2027, 1, 4)  # a Monday; fixture weeks align to it


def _many(db: Database, sql: str, rows: Sequence[tuple[Any, ...]]) -> None:
    """Bulk insert through the connection; one call per table.

    ``Database`` exposes no ``executemany`` yet (see NOTES.md); the
    private connection is used here rather than thousands of
    ``execute`` round-trips, still inside the caller's transaction.
    """
    if rows:
        db.executemany(sql, rows)


def _next_id(db: Database, table: str) -> int:
    row = db.query_one(f"SELECT COALESCE(MAX(id), 0) AS n FROM {table}")  # noqa: S608
    return int(row["n"]) + 1 if row else 1


def insert_all(
    db: Database, actor: str, prefix: str, counts: dict[str, int], rng: random.Random
) -> dict[str, int]:
    """Insert every fixture table in FK order; return created counts."""
    now = "2027-01-01T00:00:00+00:00"
    customer0 = _next_id(db, "customers")
    item0 = _next_id(db, "items")
    contract0 = _next_id(db, "contracts")
    delivery0 = _next_id(db, "deliveries")
    invoice0 = _next_id(db, "invoices")
    piece0 = _next_id(db, "pieces")
    customers = list(range(customer0, customer0 + counts["customers"]))
    items = list(range(item0, item0 + counts["items"]))
    contracts = list(range(contract0, contract0 + counts["contracts"]))

    _many(
        db,
        "INSERT INTO customers (id, code, name, kind, email, status,"
        " credit_limit_cents, payment_terms_days, created_at)"
        " VALUES (?, ?, ?, ?, ?, 'active', ?, 30, ?)",
        [
            (
                cid,
                f"{prefix}-C{i:05d}",
                f"Fixture customer {i}",
                _KINDS[i % len(_KINDS)],
                f"customer{i}@example.invalid",
                100000 + (i % 50) * 10000,
                now,
            )
            for i, cid in enumerate(customers, 1)
        ],
    )
    rental = {iid: 100 + (index % 40) * 15 for index, iid in enumerate(items)}
    _many(
        db,
        "INSERT INTO items (id, code, name, category, weight_grams, rental_cents,"
        " replacement_cents, wash_program, status, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, 'standard', 'active', ?)",
        [
            (
                iid,
                f"{prefix}-I{i:04d}",
                f"Fixture item {i}",
                _CATEGORIES[i % len(_CATEGORIES)],
                200 + (i % 20) * 50,
                rental[iid],
                rental[iid] * 12,
                now,
            )
            for i, iid in enumerate(items, 1)
        ],
    )
    _many(
        db,
        "INSERT INTO contracts (id, code, customer_id, starts_on, status,"
        " delivery_weekdays, minimum_charge_cents, created_at)"
        " VALUES (?, ?, ?, '2027-01-04', 'active', 'mon,wed,fri', 0, ?)",
        [
            (cid, f"{prefix}-K{i:05d}", customers[(i - 1) % len(customers)], now)
            for i, cid in enumerate(contracts, 1)
        ],
    )
    contract_lines: list[tuple[Any, ...]] = []
    for index, cid in enumerate(contracts):
        for offset in (0, 1):
            iid = items[(index + offset) % len(items)]
            contract_lines.append((cid, iid, 50 + (index % 10) * 10, rental[iid]))
    _many(
        db,
        "INSERT INTO contract_lines (contract_id, item_id, par_level, rental_cents)"
        " VALUES (?, ?, ?, ?)",
        contract_lines,
    )
    deliveries = list(range(delivery0, delivery0 + counts["deliveries"]))
    _many(
        db,
        "INSERT INTO deliveries (id, code, contract_id, scheduled_on, status, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        [
            (
                did,
                f"{prefix}-D{i:06d}",
                contracts[(i - 1) % len(contracts)],
                (_BASE_DATE + timedelta(days=(i % 180))).isoformat(),
                "completed" if i % 5 else "planned",
                now,
            )
            for i, did in enumerate(deliveries, 1)
        ],
    )
    delivery_lines: list[tuple[Any, ...]] = []
    for index, did in enumerate(deliveries):
        for offset, kind in enumerate(("deliver", "collect")):
            iid = items[(index + offset) % len(items)]
            planned = 20 + rng.randrange(80)
            delivery_lines.append((did, iid, kind, planned, planned, 0))
    _many(
        db,
        "INSERT INTO delivery_lines (delivery_id, item_id, kind, quantity_planned,"
        " quantity_actual, quantity_damaged) VALUES (?, ?, ?, ?, ?, ?)",
        delivery_lines,
    )
    invoices = list(range(invoice0, invoice0 + counts["invoices"]))
    invoice_rows: list[tuple[Any, ...]] = []
    invoice_lines: list[tuple[Any, ...]] = []
    line_id = _next_id(db, "invoice_lines")
    for index, iid_inv in enumerate(invoices):
        customer_id = customers[index % len(customers)]
        subtotal = 0
        for offset in (0, 1):
            item_id = items[(index + offset) % len(items)]
            quantity = 40 + (index % 25) * 4
            amount = quantity * rental[item_id]
            subtotal += amount
            invoice_lines.append(
                (
                    line_id,
                    iid_inv,
                    item_id,
                    f"Rental {prefix}-I{item_id - item0 + 1:04d}",
                    quantity,
                    rental[item_id],
                    amount,
                )
            )
            line_id += 1
        tax = subtotal * 2000 // 10000  # 20% in bps, integer throughout
        issued = _BASE_DATE + timedelta(days=28 + (index % 150))
        invoice_rows.append(
            (
                iid_inv,
                f"{prefix}-INV{iid_inv - invoice0 + 1:05d}",
                customer_id,
                issued.replace(day=1).isoformat(),
                issued.isoformat(),
                "issued",
                subtotal,
                tax,
                subtotal + tax,
                issued.isoformat(),
                (issued + timedelta(days=30)).isoformat(),
                now,
            )
        )
    _many(
        db,
        "INSERT INTO invoices (id, code, customer_id, period_start, period_end, status,"
        " subtotal_cents, tax_cents, total_cents, issued_on, due_on, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        invoice_rows,
    )
    _many(
        db,
        "INSERT INTO invoice_lines (id, invoice_id, item_id, description, quantity,"
        " unit_cents, amount_cents) VALUES (?, ?, ?, ?, ?, ?, ?)",
        invoice_lines,
    )
    _many(
        db,
        "INSERT INTO stock_balances (item_id, location, customer_id, plant_id, quantity)"
        " VALUES (?, 'plant', 0, 0, ?)",
        [(iid, 500 + (index % 30) * 25) for index, iid in enumerate(items)],
    )
    _many(
        db,
        "INSERT INTO pieces (id, tag, item_id, status, commissioned_on, wash_count, created_at)"
        " VALUES (?, ?, ?, ?, '2027-01-04', ?, ?)",
        [
            (
                pid,
                f"{prefix}-P{i:06d}",
                items[(i - 1) % len(items)],
                "plant_clean" if i % 3 else "at_customer",
                i % 60,
                now,
            )
            for i, pid in enumerate(range(piece0, piece0 + counts["pieces"]), 1)
        ],
    )
    _many(
        db,
        "INSERT INTO audit_log (actor, action, entity, entity_id, detail, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        [
            (
                actor,
                "loadfix.seed",
                "customer",
                customers[(i - 1) % len(customers)] if customers else None,
                dump_json({"code": f"{prefix}-C{(i - 1) % max(len(customers), 1) + 1:05d}"}),
                f"2027-01-{(i % 28) + 1:02d}T00:00:00+00:00",
            )
            for i in range(1, counts["audit"] + 1)
        ],
    )
    return {
        "customers": counts["customers"],
        "items": counts["items"],
        "contracts": counts["contracts"],
        "contract_lines": len(contract_lines),
        "deliveries": counts["deliveries"],
        "delivery_lines": len(delivery_lines),
        "invoices": counts["invoices"],
        "invoice_lines": len(invoice_lines),
        "stock_balances": len(items),
        "pieces": counts["pieces"],
        "audit_log": counts["audit"],
    }
