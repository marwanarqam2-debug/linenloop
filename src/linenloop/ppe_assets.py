"""Individual PPE assets: the respirator, vest or harness itself.

An asset is one physical unit with a manufacture date, an expiry
date and a next-inspection date. Expiry is explicit or derived from
the category's maximum service life; if neither exists the asset is
refused, because PPE with no stated end of life is exactly the
failure this round exists to catch. Status moves are a closed
machine: stock can be issued, quarantined or retired; issued units
come back through the issue record, never by editing the asset.
"""

from __future__ import annotations

from datetime import timedelta

from linenloop import validation as v
from linenloop import workwear_common as w
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.items import get_item
from linenloop.pieces import get_piece
from linenloop.ppe_categories import active_category, get_category
from linenloop.records import (
    check_transition,
    ensure_new_code,
    fetch_by_code,
    list_select,
)

ASSET_STATUSES = ("in_stock", "issued", "quarantined", "repair", "lost", "retired")
# Direct moves an operator may make on the asset itself. issued ->
# in_stock is deliberately absent: that is a return, recorded on the
# issue with its condition, in ppe_issues.
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "in_stock": ("quarantined", "retired", "lost"),
    "issued": ("lost",),
    "quarantined": ("in_stock", "repair", "retired"),
    "repair": ("in_stock", "quarantined", "retired"),
    "lost": ("in_stock", "retired"),
    "retired": (),
}

_SELECT = (
    "SELECT a.*, cat.code AS category_code, i.code AS item_code,"
    " p.tag AS piece_tag FROM ppe_assets a"
    " JOIN ppe_categories cat ON cat.id = a.category_id"
    " LEFT JOIN items i ON i.id = a.item_id"
    " LEFT JOIN pieces p ON p.id = a.piece_id"
)


@mutation
def add_asset(
    db: Database,
    actor: str,
    code: str,
    category_code: str,
    manufactured_on: str,
    expires_on: str | None = None,
    item_code: str | None = None,
    piece_tag: str | None = None,
    serial: str = "",
    size_label: str = "",
) -> Row:
    """Register one PPE unit, deriving expiry/inspection dates statedly.

    ``next_inspection_on`` is manufacture plus the category interval.
    An explicit expiry earlier than the derived service-life expiry
    wins (a shorter-dated unit is real); a later one is refused,
    because the category life is a ceiling, not a suggestion.
    """
    code = v.require_code(code)
    ensure_new_code(db, "ppe_assets", code, "PPE asset")
    category = active_category(db, category_code)
    made = w.parse_day(manufactured_on, "manufactured date")
    explicit = w.optional_day(expires_on, "expiry date")
    service_days = category["max_service_days"]
    derived = None
    if service_days is not None:
        derived = made + timedelta(days=int(service_days))
    if explicit is None and derived is None:
        raise StateError(
            f"category {category_code} has no max service life;"
            " pass an explicit expiry date for asset "
            f"{code}"
        )
    if explicit is not None and derived is not None and explicit > derived:
        raise StateError(
            f"expiry {explicit.isoformat()} exceeds the category service"
            f" life ending {derived.isoformat()}"
        )
    if explicit is not None:
        expires = explicit
    elif derived is not None:
        expires = derived
    else:  # unreachable: the no-expiry case raised above
        raise StateError(f"asset {code} has no expiry date")
    w.check_date_order(made, expires, "manufactured date", "expiry date")
    item_id: int | None = None
    piece_id: int | None = None
    if item_code is not None:
        item_id = int(get_item(db, item_code)["id"])
    if piece_tag is not None:
        piece = get_piece(db, piece_tag)
        if piece["status"] in ("lost", "retired"):
            raise StateError(f"piece {piece_tag} is {piece['status']}")
        if item_id is not None and int(piece["item_id"]) != item_id:
            raise StateError(f"piece {piece_tag} is item {piece['item_code']}, not {item_code}")
        piece_id = int(piece["id"])
        item_id = int(piece["item_id"])
        clash = db.query_one(
            "SELECT code FROM ppe_assets WHERE piece_id = ? AND status != 'retired'",
            (piece_id,),
        )
        if clash is not None:
            raise ConflictError(f"piece {piece_tag} is already PPE asset {clash['code']}")
    serial = v.optional_text(serial, "serial", 100)
    if serial:
        clash = db.query_one(
            "SELECT code FROM ppe_assets WHERE category_id = ? AND serial = ?"
            " AND status != 'retired'",
            (category["id"], serial),
        )
        if clash is not None:
            raise ConflictError(f"serial {serial} already registered as asset {clash['code']}")
    next_inspection = w.day_plus(made, int(category["inspection_interval_days"]))
    cursor = db.execute(
        "INSERT INTO ppe_assets (code, category_id, item_id, piece_id, serial,"
        " size_label, manufactured_on, expires_on, next_inspection_on,"
        " created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            category["id"],
            item_id,
            piece_id,
            serial,
            v.optional_text(size_label, "size label", 20),
            made.isoformat(),
            expires.isoformat(),
            next_inspection,
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "ppe_asset.add",
        "ppe_asset",
        int(cursor.lastrowid or 0),
        {"code": code, "category": category_code, "expires_on": expires.isoformat()},
    )
    return get_asset(db, code)


def get_asset(db: Database, code: str) -> Row:
    return fetch_by_code(db, _SELECT + " WHERE a.code = ?", code, "PPE asset", "asset code")


def list_assets(
    db: Database,
    category_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, ASSET_STATUSES)
    if category_code is not None:
        get_category(db, category_code)
    return list_select(
        db, _SELECT, "a.code", limit, ("cat.code", category_code), ("a.status", status)
    )


@mutation
def set_asset_status(db: Database, actor: str, code: str, status: str, note: str = "") -> Row:
    """Move an asset directly (quarantine, repair, retire, found...).

    Retiring or losing an issued asset closes its open issue in the
    same transaction, so the wearer stops counting as holding it.
    Releasing a quarantined asset whose inspection is overdue is
    refused: quarantine ends with an inspection, not a status edit.
    """
    status = v.require_choice(status, ASSET_STATUSES, "status")
    asset = get_asset(db, code)
    check_transition(str(asset["status"]), status, _TRANSITIONS, "PPE asset", code)
    note = v.optional_text(note, "condition note")
    if status == "in_stock" and asset["status"] == "quarantined":
        latest = db.query_one(
            "SELECT result, inspected_on FROM ppe_inspections WHERE asset_id = ?"
            " ORDER BY inspected_on DESC, id DESC LIMIT 1",
            (asset["id"],),
        )
        if latest is None or latest["result"] != "pass":
            raise StateError(f"asset {code} leaves quarantine only on a passing inspection")
    db.execute(
        "UPDATE ppe_assets SET status = ?, condition_note = ? WHERE id = ?",
        (status, note or asset["condition_note"], asset["id"]),
    )
    if asset["status"] == "issued" and status in ("lost", "retired"):
        db.execute(
            "UPDATE ppe_issues SET status = ?, returned_on = ?"
            " WHERE asset_id = ? AND status = 'issued'",
            (status, utc_now()[:10], asset["id"]),
        )
    db.audit(
        actor,
        "ppe_asset.status",
        "ppe_asset",
        int(asset["id"]),
        {"code": code, "from": asset["status"], "to": status},
    )
    return get_asset(db, code)


def expiring_assets(db: Database, as_of: str, within_days: int) -> list[Row]:
    """Assets expiring by ``as_of + within_days``, expired ones included."""
    day = w.parse_day(as_of, "as of")
    horizon = w.day_plus(day, w.require_count(within_days, "within days", 0, 3650))
    rows = db.query(
        _SELECT + " WHERE a.status != 'retired' AND a.expires_on <= ?"
        " ORDER BY a.expires_on, a.code",
        (horizon,),
    )
    for row in rows:
        row["days_left"] = (w.parse_day(str(row["expires_on"]), "expiry") - day).days
    return rows
