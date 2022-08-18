"""Piece life rules: wash and age limits, retirement, replacement need.

Linen dies by washes and by calendar. A life rule per item sets the
hard limits (retire at N washes or D days) and warning thresholds so
replacement stock can be ordered before the cliff. The sweep retires
only pieces physically at the plant; a piece due for retirement but
sitting at a customer is flagged for collection, not retired on paper
while it is still in service.
"""

from __future__ import annotations

from datetime import date, timedelta

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError, ValidationError
from linenloop.items import get_item
from linenloop.piece_lifecycle import move_piece


@mutation
def set_life_rule(
    db: Database,
    actor: str,
    item_code: str,
    max_washes: int | None = None,
    max_age_days: int | None = None,
    warn_washes: int | None = None,
    warn_age_days: int | None = None,
) -> Row:
    """Set or replace an item's life rule; at least one limit required."""
    item = get_item(db, item_code)
    if max_washes is None and max_age_days is None:
        raise ValidationError("a life rule needs a wash limit, an age limit, or both")
    for value, field in (
        (max_washes, "max washes"),
        (max_age_days, "max age days"),
        (warn_washes, "warn washes"),
        (warn_age_days, "warn age days"),
    ):
        if value is not None:
            v.require_int(value, field, 1, 100000)
    if warn_washes is not None and (max_washes is None or warn_washes >= max_washes):
        raise ValidationError("warn washes must be below max washes")
    if warn_age_days is not None and (max_age_days is None or warn_age_days >= max_age_days):
        raise ValidationError("warn age days must be below max age days")
    db.execute(
        "INSERT INTO piece_life_rules (item_id, max_washes, max_age_days,"
        " warn_washes, warn_age_days, updated_at) VALUES (?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(item_id) DO UPDATE SET max_washes = excluded.max_washes,"
        " max_age_days = excluded.max_age_days, warn_washes = excluded.warn_washes,"
        " warn_age_days = excluded.warn_age_days, updated_at = excluded.updated_at",
        (item["id"], max_washes, max_age_days, warn_washes, warn_age_days, utc_now()),
    )
    db.audit(actor, "piece.life_rule", "item", int(item["id"]), {"item": item_code})
    return get_life_rule(db, item_code)


def get_life_rule(db: Database, item_code: str) -> Row:
    item = get_item(db, item_code)
    row = db.query_one(
        "SELECT r.*, i.code AS item_code FROM piece_life_rules r"
        " JOIN items i ON i.id = r.item_id WHERE r.item_id = ?",
        (item["id"],),
    )
    if row is None:
        raise StateError(f"item {item_code} has no life rule")
    return row


def list_life_rules(db: Database) -> list[Row]:
    return db.query(
        "SELECT r.*, i.code AS item_code FROM piece_life_rules r"
        " JOIN items i ON i.id = r.item_id ORDER BY i.code"
    )


_DUE_SQL = {
    "due": (
        "SELECT p.tag, p.status, i.code AS item_code, p.wash_count,"
        " p.commissioned_on,"
        " CAST(julianday(?) - julianday(p.commissioned_on) AS INTEGER) AS age_days,"
        " r.max_washes AS wash_limit, r.max_age_days AS age_limit,"
        " cu.code AS customer_code, s.code AS site_code"
        " FROM pieces p JOIN items i ON i.id = p.item_id"
        " JOIN piece_life_rules r ON r.item_id = p.item_id"
        " LEFT JOIN customers cu ON cu.id = p.customer_id"
        " LEFT JOIN customer_sites s ON s.id = p.site_id"
        " WHERE p.status NOT IN ('lost', 'retired')"
        " AND ((r.max_washes IS NOT NULL AND p.wash_count >= r.max_washes)"
        "   OR (r.max_age_days IS NOT NULL"
        "       AND julianday(?) - julianday(p.commissioned_on) >= r.max_age_days))"
        " ORDER BY i.code, p.tag"
    ),
    "warn": (
        "SELECT p.tag, p.status, i.code AS item_code, p.wash_count,"
        " p.commissioned_on,"
        " CAST(julianday(?) - julianday(p.commissioned_on) AS INTEGER) AS age_days,"
        " r.warn_washes AS wash_limit, r.warn_age_days AS age_limit,"
        " cu.code AS customer_code, s.code AS site_code"
        " FROM pieces p JOIN items i ON i.id = p.item_id"
        " JOIN piece_life_rules r ON r.item_id = p.item_id"
        " LEFT JOIN customers cu ON cu.id = p.customer_id"
        " LEFT JOIN customer_sites s ON s.id = p.site_id"
        " WHERE p.status NOT IN ('lost', 'retired')"
        " AND ((r.warn_washes IS NOT NULL AND p.wash_count >= r.warn_washes)"
        "   OR (r.warn_age_days IS NOT NULL"
        "       AND julianday(?) - julianday(p.commissioned_on) >= r.warn_age_days))"
        " ORDER BY i.code, p.tag"
    ),
}


def _due_query(db: Database, as_of: date, level: str) -> list[Row]:
    return db.query(_DUE_SQL[level], (as_of.isoformat(), as_of.isoformat()))


def due_for_retirement(db: Database, as_of: str) -> list[Row]:
    """Pieces at or past a hard life limit, wherever they are."""
    return _due_query(db, v.parse_date(as_of, "as of"), "due")


def approaching_limit(db: Database, as_of: str) -> list[Row]:
    """Pieces past a warning threshold but not yet due."""
    day = v.parse_date(as_of, "as of")
    due_tags = {str(row["tag"]) for row in _due_query(db, day, "due")}
    return [row for row in _due_query(db, day, "warn") if str(row["tag"]) not in due_tags]


@mutation
def retirement_sweep(db: Database, actor: str, as_of: str) -> dict[str, object]:
    """Retire due pieces that are at the plant; flag the rest.

    The reason recorded distinguishes wash-limit from age-limit so
    purchasing can see which limit actually binds per item.
    """
    day = v.parse_date(as_of, "as of")
    stamp = f"{day.isoformat()}T00:00:00"
    retired: list[dict[str, object]] = []
    flagged: list[dict[str, object]] = []
    for row in due_for_retirement(db, as_of):
        reason = (
            "wash_limit"
            if row["wash_limit"] is not None and int(row["wash_count"]) >= int(row["wash_limit"])
            else "age_limit"
        )
        entry = {
            "tag": row["tag"],
            "item_code": row["item_code"],
            "reason": reason,
            "status": row["status"],
        }
        if row["status"] in ("plant_clean", "plant_soiled", "repair", "quarantine"):
            move_piece(db, actor, str(row["tag"]), "retire", scanned_at=stamp, note=reason)
            retired.append(entry)
        else:
            flagged.append(entry)
    return {"as_of": as_of, "retired": retired, "flagged_at_customer": flagged}


def age_profile(db: Database, as_of: str) -> list[Row]:
    """Fleet age buckets per item: 0-90, 91-180, 181-365, 366-730, older."""
    day = v.parse_date(as_of, "as of")
    return db.query(
        "SELECT i.code AS item_code,"
        " SUM(CASE WHEN age <= 90 THEN 1 ELSE 0 END) AS days_0_90,"
        " SUM(CASE WHEN age BETWEEN 91 AND 180 THEN 1 ELSE 0 END) AS days_91_180,"
        " SUM(CASE WHEN age BETWEEN 181 AND 365 THEN 1 ELSE 0 END) AS days_181_365,"
        " SUM(CASE WHEN age BETWEEN 366 AND 730 THEN 1 ELSE 0 END) AS days_366_730,"
        " SUM(CASE WHEN age > 730 THEN 1 ELSE 0 END) AS days_over_730,"
        " COUNT(*) AS pieces, ROUND(AVG(p.wash_count), 1) AS average_washes"
        " FROM (SELECT p.*, julianday(?) - julianday(p.commissioned_on) AS age"
        "       FROM pieces p WHERE p.status NOT IN ('lost', 'retired')) p"
        " JOIN items i ON i.id = p.item_id"
        " GROUP BY i.code ORDER BY i.code",
        (day.isoformat(),),
    )


def wash_distribution(db: Database, bucket: int = 25) -> list[Row]:
    """Pieces per wash-count bucket per item, for life planning."""
    v.require_int(bucket, "bucket", 1, 1000)
    return db.query(
        "SELECT i.code AS item_code,"
        " CAST(p.wash_count / ? AS INTEGER) * ? AS bucket_from,"
        " COUNT(*) AS pieces"
        " FROM pieces p JOIN items i ON i.id = p.item_id"
        " WHERE p.status NOT IN ('lost', 'retired')"
        " GROUP BY i.code, bucket_from ORDER BY i.code, bucket_from",
        (bucket, bucket),
    )


def replacement_forecast(db: Database, as_of: str, horizon_days: int = 90) -> list[Row]:
    """Pieces expected to hit a limit within the horizon, per item.

    Age limits are calendar-exact. Wash limits use each piece's own
    observed wash rate (washes over age) to project its hitting date;
    a piece never washed has no rate and is counted only if already
    due, which the report states through ``basis``.
    """
    day = v.parse_date(as_of, "as of")
    v.require_int(horizon_days, "horizon days", 1, 3650)
    horizon = day + timedelta(days=horizon_days)
    rows = db.query(
        "SELECT p.tag, i.code AS item_code, p.wash_count, p.commissioned_on,"
        " r.max_washes, r.max_age_days, i.replacement_cents"
        " FROM pieces p JOIN items i ON i.id = p.item_id"
        " JOIN piece_life_rules r ON r.item_id = p.item_id"
        " WHERE p.status NOT IN ('lost', 'retired') ORDER BY i.code, p.tag"
    )
    per_item: dict[str, dict[str, object]] = {}
    for row in rows:
        commissioned = date.fromisoformat(str(row["commissioned_on"]))
        age_days = max((day - commissioned).days, 0)
        hits: list[date] = []
        if row["max_age_days"] is not None:
            hits.append(commissioned + timedelta(days=int(row["max_age_days"])))
        if row["max_washes"] is not None:
            remaining = int(row["max_washes"]) - int(row["wash_count"])
            if remaining <= 0:
                hits.append(day)
            elif int(row["wash_count"]) > 0 and age_days > 0:
                rate = int(row["wash_count"]) / age_days
                hits.append(day + timedelta(days=int(remaining / rate)))
        if not hits or min(hits) > horizon:
            continue
        entry = per_item.setdefault(
            str(row["item_code"]),
            {
                "item_code": row["item_code"],
                "pieces_due": 0,
                "replacement_cents": 0,
                "earliest_due": None,
            },
        )
        entry["pieces_due"] = int(entry["pieces_due"]) + 1  # type: ignore[arg-type]
        entry["replacement_cents"] = int(entry["replacement_cents"]) + int(  # type: ignore[arg-type]
            row["replacement_cents"]
        )
        earliest = min(hits).isoformat()
        if entry["earliest_due"] is None or earliest < str(entry["earliest_due"]):
            entry["earliest_due"] = earliest
    return [per_item[code] for code in sorted(per_item)]
