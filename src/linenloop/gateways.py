"""Payment gateways and settlement-file import.

A settlement file is outside data, treated like a connector source:
read bounded and confined to a declared base directory, parsed
against a closed column set, amounts as decimal strings parsed
exactly (a JSON number for money is refused -- it arrived as a float
and floats are not cents). Rows that fail validation do not abort
the file and do not vanish: each becomes a settlement exception
naming its row, the batch is marked partial, and the caller exits 1.
The same file (by SHA-256) cannot be imported twice for one gateway,
because settling the same money twice is the failure this exists to
prevent.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, require_actor, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.finance2_common import require_cents, require_currency_code
from linenloop.money import parse_cents
from linenloop.platform_common import (
    MAX_SOURCE_BYTES,
    parse_json,
    read_bounded_text,
    sha256_text,
)
from linenloop.records import ensure_new_code, fetch_by_code, list_select

GATEWAY_STATUSES = ("active", "retired")
SETTLEMENT_FORMATS = ("csv", "json")
COLUMNS = (
    "settlement_ref",
    "payment_ref",
    "invoice_code",
    "gross",
    "fee",
    "net",
    "currency",
    "settled_on",
)
MAX_SETTLEMENT_ROWS = 5000
_SELECT = "SELECT * FROM payment_gateways"
_BATCH_SELECT = (
    "SELECT sb.*, pg.code AS gateway_code FROM settlement_batches sb"
    " JOIN payment_gateways pg ON pg.id = sb.gateway_id"
)


@mutation
def add_gateway(
    db: Database,
    actor: str,
    code: str,
    name: str,
    fee_bps: int,
    fee_tolerance_cents: int,
) -> Row:
    """Register a gateway with its contracted fee, stated explicitly.

    The fee expectation is what reconciliation checks against; a
    gateway with no stated fee would make every fee variance
    unjudgeable, so zero must be said, not assumed.
    """
    code = v.require_code(code)
    v.require_int(fee_bps, "fee basis points", 0, 10000)
    require_cents(fee_tolerance_cents, "fee tolerance", minimum=0)
    ensure_new_code(db, "payment_gateways", code, "payment gateway")
    cursor = db.execute(
        "INSERT INTO payment_gateways (code, name, fee_bps, fee_tolerance_cents,"
        " created_by, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (
            code,
            v.require_text(name, "name"),
            fee_bps,
            fee_tolerance_cents,
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "gateway.add",
        "payment_gateway",
        int(cursor.lastrowid or 0),
        {"code": code},
    )
    return get_gateway(db, code)


def get_gateway(db: Database, code: str) -> Row:
    return fetch_by_code(db, _SELECT + " WHERE code = ?", code, "payment gateway")


def list_gateways(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    checked = v.check_listing(limit, status, GATEWAY_STATUSES)
    return list_select(db, _SELECT, "code", limit, ("status", checked))


@mutation
def retire_gateway(db: Database, actor: str, code: str) -> Row:
    gateway = get_gateway(db, code)
    if gateway["status"] != "active":
        raise StateError(f"payment gateway {code} is already {gateway['status']}")
    db.execute("UPDATE payment_gateways SET status = 'retired' WHERE id = ?", (gateway["id"],))
    db.audit(actor, "gateway.retire", "payment_gateway", int(gateway["id"]), {"code": code})
    return get_gateway(db, code)


def _parse_rows(text: str, source_format: str) -> list[dict[str, Any]]:
    if source_format == "csv":
        reader = csv.DictReader(io.StringIO(text))
        if reader.fieldnames is None or tuple(reader.fieldnames) != COLUMNS:
            raise ValidationError(f"settlement CSV header must be exactly {','.join(COLUMNS)}")
        rows: list[dict[str, Any]] = []
        for raw in reader:
            if None in raw or any(value is None for value in raw.values()):
                raise ValidationError("settlement CSV row has the wrong number of fields")
            rows.append(dict(raw))
        return rows
    document = parse_json(text, "settlement file", MAX_SOURCE_BYTES)
    if not isinstance(document, list):
        raise ValidationError("settlement JSON must be a list of row objects")
    rows = []
    for entry in document:
        if not isinstance(entry, dict):
            raise ValidationError("settlement JSON rows must be objects")
        rows.append(entry)
    return rows


def _validate_row(raw: dict[str, Any]) -> dict[str, Any]:
    """One settlement row, exact or refused with the reason named."""
    unknown = sorted(set(raw) - set(COLUMNS))
    if unknown:
        raise ValidationError(f"unknown column(s) {unknown}")
    missing = [column for column in COLUMNS if column not in raw]
    if missing:
        raise ValidationError(f"missing column(s) {missing}")
    for column in COLUMNS:
        if not isinstance(raw[column], str):
            raise ValidationError(
                f"{column} must be a string, not {type(raw[column]).__name__}"
                " (money as a JSON number is a float, and floats are not cents)"
            )
    gross = parse_cents(raw["gross"], "gross")
    fee = parse_cents(raw["fee"], "fee")
    net = parse_cents(raw["net"], "net")
    if gross <= 0:
        raise ValidationError("gross must be positive")
    if fee < 0 or net < 0:
        raise ValidationError("fee and net must not be negative")
    if gross - fee != net:
        raise ValidationError(f"gross {gross} less fee {fee} is not net {net}")
    return {
        "settlement_ref": v.require_code(raw["settlement_ref"], "settlement ref"),
        "payment_ref": v.optional_text(raw["payment_ref"], "payment ref", 100),
        "invoice_code": v.optional_text(raw["invoice_code"], "invoice code", 64),
        "gross_cents": gross,
        "fee_cents": fee,
        "net_cents": net,
        "currency_code": require_currency_code(raw["currency"]),
        "settled_on": v.parse_date(raw["settled_on"], "settled date").isoformat(),
    }


def import_settlement_file(
    db: Database,
    actor: str,
    code: str,
    gateway_code: str,
    path: str,
    source_format: str,
    base_dir: str | None = None,
) -> Row:
    """Import one settlement file as a batch of unmatched lines.

    Not ``@mutation``: a partial import must commit its good rows and
    its exceptions before the caller reports exit 1, the same
    commit-before-report shape as CSV import. Whole-file failures
    (escaping path, wrong header, duplicate file) raise before any
    row is written.
    """
    actor = require_actor(actor)
    code = v.require_code(code)
    source_format = v.require_choice(source_format, SETTLEMENT_FORMATS, "settlement format")
    text = read_bounded_text(path, "settlement", base_dir, MAX_SOURCE_BYTES)
    digest = sha256_text(text)
    raw_rows = _parse_rows(text, source_format)
    if not raw_rows:
        raise ValidationError("settlement file has no rows")
    if len(raw_rows) > MAX_SETTLEMENT_ROWS:
        raise ValidationError(f"settlement file has more than {MAX_SETTLEMENT_ROWS} rows")
    with db.write():
        gateway = get_gateway(db, gateway_code)
        if gateway["status"] != "active":
            raise StateError(f"payment gateway {gateway_code} is retired")
        ensure_new_code(db, "settlement_batches", code, "settlement batch")
        duplicate = db.query_one(
            "SELECT code FROM settlement_batches WHERE gateway_id = ? AND source_sha256 = ?",
            (gateway["id"], digest),
        )
        if duplicate:
            raise ConflictError(f"this settlement file was already imported as {duplicate['code']}")
        cursor = db.execute(
            "INSERT INTO settlement_batches (code, gateway_id, source_name,"
            " source_sha256, source_format, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                gateway["id"],
                Path(path).name,
                digest,
                source_format,
                actor,
                utc_now(),
            ),
        )
        batch_id = int(cursor.lastrowid or 0)
        seen_refs: set[str] = set()
        ok = failed = gross_total = fee_total = net_total = 0
        for index, raw in enumerate(raw_rows, start=1):
            try:
                row = _validate_row(raw)
                if row["settlement_ref"] in seen_refs:
                    raise ValidationError(
                        f"settlement ref {row['settlement_ref']} appears twice in the file"
                    )
                seen_refs.add(str(row["settlement_ref"]))
            except ValidationError as exc:
                failed += 1
                db.execute(
                    "INSERT INTO settlement_exceptions (batch_id, row_number, kind,"
                    " detail, created_at) VALUES (?, ?, 'invalid_row', ?, ?)",
                    (batch_id, index, exc.message, utc_now()),
                )
                continue
            ok += 1
            gross_total += int(row["gross_cents"])
            fee_total += int(row["fee_cents"])
            net_total += int(row["net_cents"])
            db.execute(
                "INSERT INTO settlement_lines (batch_id, row_number, settlement_ref,"
                " payment_ref, invoice_code, gross_cents, fee_cents, net_cents,"
                " currency_code, settled_on) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    batch_id,
                    index,
                    row["settlement_ref"],
                    row["payment_ref"],
                    row["invoice_code"],
                    row["gross_cents"],
                    row["fee_cents"],
                    row["net_cents"],
                    row["currency_code"],
                    row["settled_on"],
                ),
            )
        status = "partial" if failed else "imported"
        db.execute(
            "UPDATE settlement_batches SET status = ?, rows_total = ?, rows_ok = ?,"
            " rows_failed = ?, gross_cents = ?, fee_cents = ?, net_cents = ? WHERE id = ?",
            (
                status,
                len(raw_rows),
                ok,
                failed,
                gross_total,
                fee_total,
                net_total,
                batch_id,
            ),
        )
        db.audit(
            actor,
            "settlement.import",
            "settlement_batch",
            batch_id,
            {
                "code": code,
                "gateway": gateway_code,
                "rows_ok": ok,
                "rows_failed": failed,
            },
        )
    return get_settlement_batch(db, code)


def get_settlement_batch(db: Database, code: str) -> Row:
    batch = fetch_by_code(db, _BATCH_SELECT + " WHERE sb.code = ?", code, "settlement batch")
    counts = db.query(
        "SELECT status, COUNT(*) AS n, COALESCE(SUM(gross_cents), 0) AS gross,"
        " COALESCE(SUM(net_cents), 0) AS net FROM settlement_lines"
        " WHERE batch_id = ? GROUP BY status ORDER BY status",
        (batch["id"],),
    )
    batch["lines_by_status"] = {str(row["status"]): int(row["n"]) for row in counts}
    batch["matched_gross_cents"] = sum(
        int(row["gross"]) for row in counts if row["status"] == "matched"
    )
    batch["matched_net_cents"] = sum(
        int(row["net"]) for row in counts if row["status"] == "matched"
    )
    open_exceptions = db.query_one(
        "SELECT COUNT(*) AS n FROM settlement_exceptions WHERE batch_id = ? AND status = 'open'",
        (batch["id"],),
    )
    batch["open_exceptions"] = int(open_exceptions["n"]) if open_exceptions else 0
    batch["lines"] = db.query(
        "SELECT sl.*, cp.code AS customer_payment_code FROM settlement_lines sl"
        " LEFT JOIN customer_payments cp ON cp.id = sl.customer_payment_id"
        " WHERE sl.batch_id = ? ORDER BY sl.row_number",
        (batch["id"],),
    )
    return batch


def list_settlement_batches(
    db: Database, gateway_code: str | None = None, limit: int = 500
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    return list_select(db, _BATCH_SELECT, "sb.code", limit, ("pg.code", gateway_code))
