"""Settlement matching: lines to customer payments, exceptions out.

Matching is exact or it is an exception. A line matches when its
payment reference names exactly one customer payment, the gross
equals that payment to the cent, the currency is the ledger base,
the settlement does not predate the payment, any named invoice is
one the payment actually allocated to, and the fee is the contracted
fee within the stated tolerance. Anything else -- unknown reference,
ambiguous reference, amount drift, a payment already settled by
another line -- becomes a named exception for a human, never a
best-effort match. Exceptions are resolved or waived with a reason;
waiving records the decision, it does not rewrite the line.
"""

from __future__ import annotations

from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError
from linenloop.finance2_common import fee_cents as expected_fee
from linenloop.gateways import get_gateway, get_settlement_batch
from linenloop.records import list_select

EXCEPTION_STATUSES = ("open", "resolved", "waived")


def _open_exception(db: Database, batch_id: int, line_id: int, kind: str, detail: str) -> None:
    existing = db.query_one(
        "SELECT id FROM settlement_exceptions WHERE line_id = ? AND kind = ? AND status = 'open'",
        (line_id, kind),
    )
    if existing:
        return
    db.execute(
        "INSERT INTO settlement_exceptions (batch_id, line_id, kind, detail, created_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (batch_id, line_id, kind, detail, utc_now()),
    )


def _candidates(db: Database, payment_ref: str) -> list[Row]:
    if not payment_ref:
        return []
    return db.query(
        "SELECT cp.*, cu.code AS customer_code FROM customer_payments cp"
        " JOIN customers cu ON cu.id = cp.customer_id WHERE cp.reference = ? ORDER BY cp.code",
        (payment_ref,),
    )


def _check_line(db: Database, gateway: Row, line: Row, payment: Row) -> list[tuple[str, str]]:
    """Every reason this line cannot settle this payment, named."""
    problems: list[tuple[str, str]] = []
    if line["currency_code"] != "USD":
        problems.append(
            (
                "unsupported_currency",
                f"line currency {line['currency_code']} is not USD",
            )
        )
    if int(line["gross_cents"]) != int(payment["amount_cents"]):
        problems.append(
            (
                "amount_mismatch",
                f"gross {line['gross_cents']} != payment {payment['code']}"
                f" amount {payment['amount_cents']}",
            )
        )
    if str(line["settled_on"]) < str(payment["paid_on"]):
        problems.append(
            (
                "settled_before_payment",
                f"settled {line['settled_on']} before payment date {payment['paid_on']}",
            )
        )
    if line["invoice_code"]:
        allocated = db.query_one(
            "SELECT pa.amount_cents FROM payment_allocations pa"
            " JOIN invoices inv ON inv.id = pa.invoice_id"
            " WHERE pa.customer_payment_id = ? AND inv.code = ?",
            (payment["id"], line["invoice_code"]),
        )
        if allocated is None:
            problems.append(
                (
                    "invoice_not_allocated",
                    f"payment {payment['code']} did not allocate to {line['invoice_code']}",
                )
            )
    fee_expected = expected_fee(int(line["gross_cents"]), int(gateway["fee_bps"]))
    variance = abs(int(line["fee_cents"]) - fee_expected)
    if variance > int(gateway["fee_tolerance_cents"]):
        problems.append(
            (
                "fee_variance",
                f"fee {line['fee_cents']} vs expected {fee_expected}"
                f" at {gateway['fee_bps']} bps (variance {variance})",
            )
        )
    settled = db.query_one(
        "SELECT sl.settlement_ref FROM settlement_lines sl"
        " WHERE sl.customer_payment_id = ? AND sl.status = 'matched' AND sl.id <> ?",
        (payment["id"], line["id"]),
    )
    if settled:
        problems.append(
            (
                "duplicate_settlement",
                f"payment {payment['code']} already settled by {settled['settlement_ref']}",
            )
        )
    return problems


def _apply_match(db: Database, actor: str, line: Row, payment: Row) -> None:
    db.execute(
        "UPDATE settlement_lines SET status = 'matched', customer_payment_id = ?,"
        " matched_by = ?, matched_at = ? WHERE id = ?",
        (payment["id"], actor, utc_now(), line["id"]),
    )


@mutation
def match_settlement_batch(db: Database, actor: str, code: str) -> dict[str, Any]:
    """Match every unmatched line that can match exactly; exception the rest."""
    batch = get_settlement_batch(db, code)
    gateway = get_gateway(db, str(batch["gateway_code"]))
    lines = db.query(
        "SELECT * FROM settlement_lines WHERE batch_id = ? AND status = 'unmatched'"
        " ORDER BY row_number",
        (batch["id"],),
    )
    matched = exceptioned = 0
    for line in lines:
        candidates = _candidates(db, str(line["payment_ref"]))
        if not candidates:
            _open_exception(
                db,
                int(batch["id"]),
                int(line["id"]),
                "unknown_payment_ref",
                f"no customer payment carries reference {line['payment_ref']!r}",
            )
            exceptioned += 1
            continue
        if len(candidates) > 1:
            _open_exception(
                db,
                int(batch["id"]),
                int(line["id"]),
                "ambiguous_payment_ref",
                "reference names payments " + ", ".join(str(c["code"]) for c in candidates),
            )
            exceptioned += 1
            continue
        problems = _check_line(db, gateway, line, candidates[0])
        if problems:
            for kind, detail in problems:
                _open_exception(db, int(batch["id"]), int(line["id"]), kind, detail)
            exceptioned += 1
            continue
        _apply_match(db, actor, line, candidates[0])
        matched += 1
    remaining = db.query_one(
        "SELECT COUNT(*) AS n FROM settlement_lines WHERE batch_id = ? AND status = 'unmatched'",
        (batch["id"],),
    )
    unmatched = int(remaining["n"]) if remaining else 0
    status = "matched" if unmatched == 0 and int(batch["rows_failed"]) == 0 else "partial"
    if unmatched and matched == 0 and exceptioned == 0:
        status = str(batch["status"])
    db.execute("UPDATE settlement_batches SET status = ? WHERE id = ?", (status, batch["id"]))
    db.audit(
        actor,
        "settlement.match",
        "settlement_batch",
        int(batch["id"]),
        {"code": code, "matched": matched, "exceptioned": exceptioned},
    )
    result = get_settlement_batch(db, code)
    result["matched_now"] = matched
    result["exceptioned_now"] = exceptioned
    return result


@mutation
def manual_match(
    db: Database,
    actor: str,
    batch_code: str,
    settlement_ref: str,
    payment_code: str,
    reason: str,
) -> Row:
    """Match one line to a named payment, for ambiguous references.

    The exactness checks still run: a human choosing *which* payment
    is judgement, a human waiving an amount mismatch is a write-off,
    and this is not that. The reason is recorded in the audit trail.
    """
    v.require_text(reason, "reason")
    batch = get_settlement_batch(db, batch_code)
    gateway = get_gateway(db, str(batch["gateway_code"]))
    line = db.query_one(
        "SELECT * FROM settlement_lines WHERE batch_id = ? AND settlement_ref = ?",
        (batch["id"], v.require_code(settlement_ref, "settlement ref")),
    )
    if line is None:
        raise NotFoundError(f"no settlement line {settlement_ref} in batch {batch_code}")
    if line["status"] != "unmatched":
        raise StateError(f"settlement line {settlement_ref} is {line['status']}")
    payment = db.query_one(
        "SELECT * FROM customer_payments WHERE code = ?",
        (v.require_code(payment_code),),
    )
    if payment is None:
        raise NotFoundError(f"no such customer payment: {payment_code}")
    problems = _check_line(db, gateway, line, payment)
    if problems:
        raise ConflictError(
            "manual match refused: " + "; ".join(detail for _kind, detail in problems)
        )
    _apply_match(db, actor, line, payment)
    db.execute(
        "UPDATE settlement_exceptions SET status = 'resolved', resolution = ?,"
        " resolved_by = ?, resolved_at = ? WHERE line_id = ? AND status = 'open'",
        (f"manual match to {payment_code}: {reason}", actor, utc_now(), line["id"]),
    )
    db.audit(
        actor,
        "settlement.manual_match",
        "settlement_batch",
        int(batch["id"]),
        {"settlement_ref": settlement_ref, "payment": payment_code, "reason": reason},
    )
    return get_settlement_batch(db, batch_code)


def list_exceptions(
    db: Database, batch_code: str, status: str | None = "open", limit: int = 500
) -> list[Row]:
    batch = get_settlement_batch(db, batch_code)
    checked = v.check_listing(limit, status, EXCEPTION_STATUSES) if status else None
    v.require_int(limit, "limit", 1, 10000)
    return list_select(
        db,
        "SELECT se.*, sl.settlement_ref FROM settlement_exceptions se"
        " LEFT JOIN settlement_lines sl ON sl.id = se.line_id",
        "se.id",
        limit,
        ("se.batch_id", int(batch["id"])),
        ("se.status", checked),
    )


@mutation
def resolve_exception(
    db: Database, actor: str, exception_id: int, outcome: str, resolution: str
) -> Row:
    """Close an exception as resolved or waived, with the reason kept."""
    outcome = v.require_choice(outcome, ("resolved", "waived"), "outcome")
    v.require_int(exception_id, "exception id", minimum=1)
    row = db.query_one("SELECT * FROM settlement_exceptions WHERE id = ?", (exception_id,))
    if row is None:
        raise NotFoundError(f"no such settlement exception: {exception_id}")
    if row["status"] != "open":
        raise StateError(f"settlement exception {exception_id} is {row['status']}")
    db.execute(
        "UPDATE settlement_exceptions SET status = ?, resolution = ?, resolved_by = ?,"
        " resolved_at = ? WHERE id = ?",
        (
            outcome,
            v.require_text(resolution, "resolution"),
            actor,
            utc_now(),
            exception_id,
        ),
    )
    db.audit(
        actor,
        "settlement.exception",
        "settlement_exception",
        exception_id,
        {"outcome": outcome, "kind": row["kind"]},
    )
    updated = db.query_one("SELECT * FROM settlement_exceptions WHERE id = ?", (exception_id,))
    if updated is None:  # pragma: no cover - row was just updated
        raise NotFoundError(f"no such settlement exception: {exception_id}")
    return updated


def unmatched_payments(db: Database, as_of: str, limit: int = 500) -> list[Row]:
    """Card/gateway-style payments with no matched settlement line yet.

    The other direction of reconciliation: money recorded as received
    that no gateway has settled. Cash and cheque are excluded -- they
    settle at the bank, not through a gateway file.
    """
    day = v.parse_date(as_of, "as-of date")
    v.require_int(limit, "limit", 1, 10000)
    return db.query(
        "SELECT cp.code, cp.amount_cents, cp.method, cp.reference, cp.paid_on,"
        " cu.code AS customer_code FROM customer_payments cp"
        " JOIN customers cu ON cu.id = cp.customer_id"
        " WHERE cp.method IN ('card', 'direct_debit') AND cp.paid_on <= ?"
        " AND NOT EXISTS (SELECT 1 FROM settlement_lines sl"
        "   WHERE sl.customer_payment_id = cp.id AND sl.status = 'matched')"
        " ORDER BY cp.paid_on, cp.code LIMIT ?",
        (day.isoformat(), limit),
    )


def exception_summary(db: Database, batch_code: str) -> dict[str, Any]:
    """Open exceptions by kind for one batch: what blocks settlement."""
    batch = get_settlement_batch(db, batch_code)
    rows = db.query(
        "SELECT kind, status, COUNT(*) AS n FROM settlement_exceptions"
        " WHERE batch_id = ? GROUP BY kind, status ORDER BY kind, status",
        (batch["id"],),
    )
    by_kind: dict[str, dict[str, int]] = {}
    for row in rows:
        entry = by_kind.setdefault(str(row["kind"]), {"open": 0, "resolved": 0, "waived": 0})
        entry[str(row["status"])] = int(row["n"])
    return {
        "batch_code": batch_code,
        "by_kind": by_kind,
        "open": sum(entry["open"] for entry in by_kind.values()),
    }
