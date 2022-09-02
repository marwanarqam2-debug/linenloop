"""Individually tagged pieces: the register under the pooled balances.

A pool balance says forty sheets are at a site; a piece register says
which forty, when each entered service, how often it has been washed and
where it was last scanned. Tags are either printed barcodes (an operator
code with a Luhn check digit when the body is numeric, so a mis-keyed
digit is caught at the scanner) or RFID EPCs (24 hexadecimal digits).
Tag identity is global and permanent: a retired tag is never reused,
because traceability history hangs off it.
"""

from __future__ import annotations

import json
import re
from datetime import date

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.items import get_item
from linenloop.plants import get_plant
from linenloop.records import optional_where

TAG_KINDS = ("barcode", "rfid")
PIECE_STATUSES = (
    "plant_clean",
    "plant_soiled",
    "in_wash",
    "in_transit",
    "at_customer",
    "repair",
    "quarantine",
    "lost",
    "retired",
)
# Statuses in which a piece is still part of the working fleet.
ACTIVE_STATUSES = tuple(s for s in PIECE_STATUSES if s not in ("lost", "retired"))

_BARCODE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,63}$")
_RFID_RE = re.compile(r"^[0-9A-Fa-f]{24}$")

_SELECT = (
    "SELECT p.*, i.code AS item_code, i.name AS item_name, i.category AS item_category,"
    " pl.code AS plant_code, cu.code AS customer_code, s.code AS site_code,"
    " b.code AS batch_code, d.code AS delivery_code"
    " FROM pieces p JOIN items i ON i.id = p.item_id"
    " LEFT JOIN plants pl ON pl.id = p.plant_id"
    " LEFT JOIN customers cu ON cu.id = p.customer_id"
    " LEFT JOIN customer_sites s ON s.id = p.site_id"
    " LEFT JOIN wash_batches b ON b.id = p.batch_id"
    " LEFT JOIN deliveries d ON d.id = p.delivery_id"
)


def luhn_check_digit(body: str) -> int:
    """The Luhn check digit for a numeric barcode body."""
    total = 0
    for index, char in enumerate(reversed(body)):
        digit = int(char)
        if index % 2 == 0:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return (10 - total % 10) % 10


def require_tag(tag: str, tag_kind: str) -> str:
    """Validate and normalise a tag for its kind; fail loudly otherwise.

    RFID EPCs normalise to upper case (readers disagree on case, the
    register must not). Numeric barcodes of eight or more digits must
    carry a valid trailing Luhn check digit; shorter or alphanumeric
    operator codes are accepted as printed.
    """
    kind = v.require_choice(tag_kind, TAG_KINDS, "tag kind")
    cleaned = tag.strip()
    if kind == "rfid":
        if not _RFID_RE.match(cleaned):
            raise ValidationError(f"rfid tag must be 24 hexadecimal digits: {tag!r}")
        return cleaned.upper()
    if not _BARCODE_RE.match(cleaned):
        raise ValidationError(f"barcode tag must be 3-64 letters, digits, '.', '_' or '-': {tag!r}")
    if cleaned.isdigit() and len(cleaned) >= 8:
        body, check = cleaned[:-1], int(cleaned[-1])
        if luhn_check_digit(body) != check:
            raise ValidationError(
                f"barcode tag {tag!r} fails its check digit; "
                "it was probably mis-scanned or mis-keyed"
            )
    return cleaned


def infer_tag_kind(tag: str) -> str:
    """Guess the kind of a raw scan: 24 hex digits read as RFID."""
    return "rfid" if _RFID_RE.match(tag.strip()) else "barcode"


def normalise_scan(tag: str) -> str:
    """Normalise a raw scanned value the way the register stored it."""
    cleaned = tag.strip()
    return cleaned.upper() if _RFID_RE.match(cleaned) else cleaned


@mutation
def register_piece(
    db: Database,
    actor: str,
    tag: str,
    item_code: str,
    tag_kind: str = "barcode",
    plant_code: str | None = None,
    commissioned_on: str | None = None,
    wash_count: int = 0,
) -> Row:
    """Commission one tagged piece into the clean plant pool."""
    kind = v.require_choice(tag_kind, TAG_KINDS, "tag kind")
    tag = require_tag(tag, kind)
    item = get_item(db, item_code)
    if item["status"] == "retired":
        raise StateError(f"item {item_code} is retired; no new pieces join it")
    if db.query_one("SELECT id FROM pieces WHERE tag = ?", (tag,)):
        raise ConflictError(f"piece tag already registered: {tag}")
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else None
    commissioned = (
        v.parse_date(commissioned_on, "commissioned on").isoformat()
        if commissioned_on
        else date.today().isoformat()
    )
    v.require_int(wash_count, "wash count", 0, 100000)
    cursor = db.execute(
        "INSERT INTO pieces (tag, tag_kind, item_id, plant_id, commissioned_on,"
        " wash_count, last_scan_at, last_location, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            tag,
            kind,
            item["id"],
            plant_id,
            commissioned,
            wash_count,
            f"{commissioned}T00:00:00",
            f"plant:{plant_code}" if plant_code else "plant",
            utc_now(),
        ),
    )
    piece_id = int(cursor.lastrowid or 0)
    db.execute(
        "INSERT INTO piece_events (piece_id, event_kind, to_status, plant_id,"
        " scanned_at, actor, source, note, created_at)"
        " VALUES (?, 'commission', 'plant_clean', ?, ?, ?, 'manual', ?, ?)",
        (piece_id, plant_id, f"{commissioned}T00:00:00", actor, f"item {item_code}", utc_now()),
    )
    db.audit(actor, "piece.register", "piece", piece_id, {"tag": tag, "item": item_code})
    return get_piece(db, tag)


@mutation
def register_piece_range(
    db: Database,
    actor: str,
    item_code: str,
    prefix: str,
    first_serial: int,
    count: int,
    plant_code: str | None = None,
    commissioned_on: str | None = None,
    serial_width: int = 6,
) -> dict[str, object]:
    """Commission a run of sequentially tagged pieces in one transaction.

    The whole range is refused if any tag in it already exists: a part-
    commissioned bale whose labels were printed as a set is worse than
    none, because the missing serials look like losses later.
    """
    prefix = v.require_code(prefix, "tag prefix")
    v.require_int(first_serial, "first serial", 0, 10**9)
    v.require_int(count, "count", 1, 10000)
    v.require_int(serial_width, "serial width", 1, 12)
    tags = [f"{prefix}-{first_serial + offset:0{serial_width}d}" for offset in range(count)]
    existing = db.query(
        "SELECT tag FROM pieces WHERE tag IN (SELECT value FROM json_each(?))",
        (_json_list(tags),),
    )
    if existing:
        names = ", ".join(str(row["tag"]) for row in existing[:5])
        raise ConflictError(
            f"{len(existing)} tag(s) in the range already exist ({names}); nothing was commissioned"
        )
    for tag in tags:
        register_piece(db, actor, tag, item_code, "barcode", plant_code, commissioned_on)
    return {
        "item_code": item_code,
        "registered": count,
        "first_tag": tags[0],
        "last_tag": tags[-1],
        "plant_code": plant_code,
    }


def _json_list(values: list[str]) -> str:
    return json.dumps(values)


def get_piece(db: Database, tag: str) -> Row:
    cleaned = normalise_scan(tag)
    row = db.query_one(_SELECT + " WHERE p.tag = ?", (cleaned,))
    if row is None:
        raise NotFoundError(f"no such piece: {tag}")
    return row


def find_piece(db: Database, tag: str) -> Row | None:
    """The piece for a tag, or None: scans report unknowns, not errors."""
    return db.query_one(_SELECT + " WHERE p.tag = ?", (normalise_scan(tag),))


def list_pieces(
    db: Database,
    item_code: str | None = None,
    status: str | None = None,
    customer_code: str | None = None,
    plant_code: str | None = None,
    tag_kind: str | None = None,
    limit: int = 500,
) -> list[Row]:
    if status is not None:
        status = v.require_choice(status, PIECE_STATUSES, "status")
    if tag_kind is not None:
        tag_kind = v.require_choice(tag_kind, TAG_KINDS, "tag kind")
    v.require_int(limit, "limit", 1, 10000)
    where, params = optional_where(
        ("i.code", item_code),
        ("p.status", status),
        ("cu.code", customer_code),
        ("pl.code", plant_code),
        ("p.tag_kind", tag_kind),
    )
    return db.query(f"{_SELECT}{where} ORDER BY p.tag LIMIT ?", (*params, limit))


def piece_counts(db: Database) -> list[Row]:
    """Fleet shape: pieces per item and status, for the register summary."""
    return db.query(
        "SELECT i.code AS item_code, p.status, COUNT(*) AS pieces,"
        " COALESCE(SUM(p.wash_count), 0) AS total_washes,"
        " COALESCE(AVG(p.wash_count), 0) AS average_washes"
        " FROM pieces p JOIN items i ON i.id = p.item_id"
        " GROUP BY i.code, p.status ORDER BY i.code, p.status"
    )


def tagged_coverage(db: Database) -> list[Row]:
    """Tagged pieces versus pooled stock per item.

    Traceability only covers what is tagged; this report states the
    coverage honestly instead of implying the whole pool is tracked.
    """
    return db.query(
        "SELECT i.code AS item_code,"
        " (SELECT COUNT(*) FROM pieces p WHERE p.item_id = i.id"
        "   AND p.status NOT IN ('lost', 'retired')) AS tagged_pieces,"
        " COALESCE((SELECT SUM(quantity) FROM stock_balances b"
        "   WHERE b.item_id = i.id AND b.location != 'retired'), 0) AS pooled_pieces"
        " FROM items i ORDER BY i.code"
    )
