"""Uniform wearers, fitting profiles and size exchanges.

A wearer is a named person at a customer site; their fitting profile
records the size and number of sets issued per uniform item, so a
replacement order does not start from a guess. A size exchange moves
the profile to the new size and records why, keeping the history of
what was worn before. Size demand rolls profiles up by item and size
for purchasing.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.customers import get_customer
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.items import get_item
from linenloop.records import ensure_new_code, fetch_by_code
from linenloop.sites import get_site

WEARER_STATUSES = ("active", "left")


@mutation
def add_wearer(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    name: str,
    site_code: str | None = None,
    department: str = "",
) -> Row:
    code = v.require_code(code)
    ensure_new_code(db, "wearers", code, "wearer")
    customer = get_customer(db, customer_code)
    site_id = int(get_site(db, customer_code, site_code)["id"]) if site_code else None
    cursor = db.execute(
        "INSERT INTO wearers (code, customer_id, site_id, name, department, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (
            code,
            customer["id"],
            site_id,
            v.require_text(name, "name"),
            v.optional_text(department, "department", 100),
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "wearer.add",
        "wearer",
        int(cursor.lastrowid or 0),
        {"code": code, "customer": customer_code},
    )
    return get_wearer(db, code)


_SELECT = (
    "SELECT w.*, c.code AS customer_code, s.code AS site_code FROM wearers w"
    " JOIN customers c ON c.id = w.customer_id"
    " LEFT JOIN customer_sites s ON s.id = w.site_id"
)


def get_wearer(db: Database, code: str) -> Row:
    wearer = fetch_by_code(db, _SELECT + " WHERE w.code = ?", code, "wearer")
    wearer["profile"] = db.query(
        "SELECT i.code AS item_code, fp.size_label, fp.sets_issued, fp.measured_on,"
        " fp.notes FROM fitting_profiles fp JOIN items i ON i.id = fp.item_id"
        " WHERE fp.wearer_id = ? ORDER BY i.code",
        (wearer["id"],),
    )
    return wearer


def list_wearers(
    db: Database, customer_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    v.check_listing(limit)
    rows = db.query(_SELECT + " ORDER BY w.code LIMIT ?", (limit,))
    if customer_code is not None:
        rows = [row for row in rows if row["customer_code"] == customer_code]
    if status is not None:
        rows = [row for row in rows if row["status"] == status]
    return rows


@mutation
def set_wearer_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, WEARER_STATUSES, "wearer status")
    wearer = get_wearer(db, code)
    if wearer["status"] == status:
        raise StateError(f"wearer {code} is already {status}")
    db.execute("UPDATE wearers SET status = ? WHERE id = ?", (status, wearer["id"]))
    db.audit(actor, "wearer.status", "wearer", int(wearer["id"]), {"code": code, "status": status})
    return get_wearer(db, code)


@mutation
def set_fitting(
    db: Database,
    actor: str,
    wearer_code: str,
    item_code: str,
    size_label: str,
    sets_issued: int = 1,
    measured_on: str | None = None,
    notes: str = "",
) -> Row:
    wearer = get_wearer(db, wearer_code)
    if wearer["status"] != "active":
        raise StateError(f"wearer {wearer_code} has left; profile is frozen")
    item = get_item(db, item_code)
    size_label = v.require_text(size_label, "size label", 20)
    v.require_int(sets_issued, "sets issued", minimum=1, maximum=50)
    measured = v.parse_date(measured_on, "measured date") if measured_on else None
    db.execute(
        "INSERT INTO fitting_profiles (wearer_id, item_id, size_label, sets_issued,"
        " measured_on, notes) VALUES (?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(wearer_id, item_id) DO UPDATE SET"
        " size_label = excluded.size_label, sets_issued = excluded.sets_issued,"
        " measured_on = excluded.measured_on, notes = excluded.notes",
        (
            wearer["id"],
            item["id"],
            size_label,
            sets_issued,
            measured.isoformat() if measured else utc_now()[:10],
            v.optional_text(notes, "notes"),
        ),
    )
    db.audit(
        actor,
        "wearer.fitting",
        "wearer",
        int(wearer["id"]),
        {"code": wearer_code, "item": item_code, "size": size_label},
    )
    return get_wearer(db, wearer_code)


@mutation
def exchange_size(
    db: Database,
    actor: str,
    code: str,
    wearer_code: str,
    item_code: str,
    to_size: str,
    exchanged_on: str,
    quantity: int = 1,
    reason: str = "",
) -> Row:
    code = v.require_code(code)
    ensure_new_code(db, "size_exchanges", code, "size exchange")
    wearer = get_wearer(db, wearer_code)
    if wearer["status"] != "active":
        raise StateError(f"wearer {wearer_code} has left")
    item = get_item(db, item_code)
    to_size = v.require_text(to_size, "new size", 20)
    v.require_int(quantity, "quantity", minimum=1)
    exchanged = v.parse_date(exchanged_on, "exchange date")
    profile = db.query_one(
        "SELECT * FROM fitting_profiles WHERE wearer_id = ? AND item_id = ?",
        (wearer["id"], item["id"]),
    )
    if profile is None:
        raise StateError(f"wearer {wearer_code} has no fitting for {item_code}")
    from_size = str(profile["size_label"])
    if from_size == to_size:
        raise ConflictError(f"wearer {wearer_code} already wears {to_size} for {item_code}")
    if quantity > int(profile["sets_issued"]):
        raise ConflictError(f"exchange of {quantity} exceeds {profile['sets_issued']} sets issued")
    cursor = db.execute(
        "INSERT INTO size_exchanges (code, wearer_id, item_id, from_size, to_size,"
        " quantity, reason, exchanged_on, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            wearer["id"],
            item["id"],
            from_size,
            to_size,
            quantity,
            v.optional_text(reason, "reason"),
            exchanged.isoformat(),
            actor,
            utc_now(),
        ),
    )
    db.execute(
        "UPDATE fitting_profiles SET size_label = ?, measured_on = ? WHERE id = ?",
        (to_size, exchanged.isoformat(), profile["id"]),
    )
    db.audit(
        actor,
        "wearer.exchange",
        "wearer",
        int(wearer["id"]),
        {"code": code, "item": item_code, "from": from_size, "to": to_size},
    )
    _ = cursor
    return {
        "code": code,
        "wearer_code": wearer_code,
        "item_code": item_code,
        "from_size": from_size,
        "to_size": to_size,
        "quantity": quantity,
        "exchanged_on": exchanged.isoformat(),
    }


def exchange_history(db: Database, wearer_code: str) -> list[Row]:
    wearer = get_wearer(db, wearer_code)
    return db.query(
        "SELECT se.code, i.code AS item_code, se.from_size, se.to_size, se.quantity,"
        " se.reason, se.exchanged_on FROM size_exchanges se"
        " JOIN items i ON i.id = se.item_id WHERE se.wearer_id = ?"
        " ORDER BY se.exchanged_on, se.code",
        (wearer["id"],),
    )


def size_demand(db: Database, customer_code: str | None = None) -> list[Row]:
    """Sets required by item and size across active wearers."""
    rows = db.query(
        "SELECT i.code AS item_code, fp.size_label, COUNT(*) AS wearers,"
        " SUM(fp.sets_issued) AS sets FROM fitting_profiles fp"
        " JOIN wearers w ON w.id = fp.wearer_id AND w.status = 'active'"
        " JOIN items i ON i.id = fp.item_id"
        " JOIN customers c ON c.id = w.customer_id"
        " WHERE (? IS NULL OR c.code = ?)"
        " GROUP BY i.code, fp.size_label ORDER BY i.code, fp.size_label",
        (customer_code, customer_code),
    )
    return rows
