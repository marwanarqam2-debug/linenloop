"""Locker banks and the lockers in them.

A bank is a physical run of lockers at one customer site. Lockers
are generated in a stated run (prefix, first number, count, kind,
capacity) or added one by one; labels are unique within the bank
and codes are global. Clean and soiled compartments are distinct
kinds because the whole point of the wardrobe system is that clean
garments never share a compartment with soiled ones. A bank under
maintenance takes no new assignments or rounds.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop import workwear_common as w
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.records import (
    check_transition,
    ensure_new_code,
    fetch_by_code,
    list_select,
)

BANK_STATUSES = ("active", "maintenance", "retired")
LOCKER_STATUSES = ("available", "assigned", "out_of_service", "retired")
COMPARTMENT_KINDS = ("clean", "soiled", "personal", "mixed")
_BANK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("maintenance", "retired"),
    "maintenance": ("active", "retired"),
    "retired": (),
}
_LOCKER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "available": ("out_of_service", "retired"),
    "assigned": (),
    "out_of_service": ("available", "retired"),
    "retired": (),
}

_BANK_SELECT = (
    "SELECT b.*, cu.code AS customer_code, s.code AS site_code"
    " FROM locker_banks b"
    " JOIN customers cu ON cu.id = b.customer_id"
    " JOIN customer_sites s ON s.id = b.site_id"
)
_LOCKER_SELECT = (
    "SELECT l.*, b.code AS bank_code, cu.code AS customer_code,"
    " s.code AS site_code, wr.code AS wearer_code"
    " FROM lockers l"
    " JOIN locker_banks b ON b.id = l.bank_id"
    " JOIN customers cu ON cu.id = b.customer_id"
    " JOIN customer_sites s ON s.id = b.site_id"
    " LEFT JOIN locker_assignments la"
    "   ON la.locker_id = l.id AND la.status = 'active'"
    " LEFT JOIN wearers wr ON wr.id = la.wearer_id"
)


@mutation
def add_bank(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    site_code: str,
    name: str,
    location: str = "",
) -> Row:
    code = v.require_code(code)
    ensure_new_code(db, "locker_banks", code, "locker bank")
    customer = w.active_customer(db, customer_code)
    site = w.active_site(db, customer_code, site_code)
    cursor = db.execute(
        "INSERT INTO locker_banks (code, customer_id, site_id, name, location,"
        " created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            customer["id"],
            site["id"],
            v.require_text(name, "name"),
            v.optional_text(location, "location"),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "locker_bank.add",
        "locker_bank",
        int(cursor.lastrowid or 0),
        {"code": code, "customer": customer_code, "site": site_code},
    )
    return get_bank(db, code)


def get_bank(db: Database, code: str) -> Row:
    return fetch_by_code(db, _BANK_SELECT + " WHERE b.code = ?", code, "locker bank")


def active_bank(db: Database, code: str) -> Row:
    bank = get_bank(db, code)
    if bank["status"] != "active":
        raise StateError(f"locker bank {code} is {bank['status']}")
    return bank


def list_banks(
    db: Database,
    customer_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, BANK_STATUSES)
    return list_select(
        db, _BANK_SELECT, "b.code", limit, ("cu.code", customer_code), ("b.status", status)
    )


@mutation
def set_bank_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, BANK_STATUSES, "status")
    bank = get_bank(db, code)
    check_transition(str(bank["status"]), status, _BANK_TRANSITIONS, "locker bank", code)
    if status == "retired":
        assigned = db.query_one(
            "SELECT COUNT(*) AS n FROM lockers WHERE bank_id = ? AND status = 'assigned'",
            (bank["id"],),
        )
        if assigned and int(assigned["n"]) > 0:
            raise ConflictError(
                f"bank {code} has {assigned['n']} assigned locker(s); release them before retiring"
            )
    db.execute("UPDATE locker_banks SET status = ? WHERE id = ?", (status, bank["id"]))
    db.audit(
        actor,
        "locker_bank.status",
        "locker_bank",
        int(bank["id"]),
        {"code": code, "from": bank["status"], "to": status},
    )
    return get_bank(db, code)


def _insert_locker(db: Database, bank: Row, code: str, label: str, kind: str, capacity: int) -> int:
    ensure_new_code(db, "lockers", code, "locker")
    clash = db.query_one(
        "SELECT code FROM lockers WHERE bank_id = ? AND label = ?", (bank["id"], label)
    )
    if clash is not None:
        raise ConflictError(f"label {label} already exists in bank {bank['code']}")
    cursor = db.execute(
        "INSERT INTO lockers (code, bank_id, label, compartment_kind,"
        " capacity_pieces, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (code, bank["id"], label, kind, capacity, utc_now()),
    )
    return int(cursor.lastrowid or 0)


@mutation
def add_locker(
    db: Database,
    actor: str,
    code: str,
    bank_code: str,
    label: str,
    compartment_kind: str,
    capacity_pieces: int,
) -> Row:
    code = v.require_code(code)
    bank = active_bank(db, bank_code)
    locker_id = _insert_locker(
        db,
        bank,
        code,
        v.require_text(label, "label", 50),
        v.require_choice(compartment_kind, COMPARTMENT_KINDS, "compartment kind"),
        w.require_count(capacity_pieces, "capacity pieces", 1, 1000),
    )
    db.audit(
        actor,
        "locker.add",
        "locker",
        locker_id,
        {"code": code, "bank": bank_code, "kind": compartment_kind},
    )
    return get_locker(db, code)


@mutation
def generate_lockers(
    db: Database,
    actor: str,
    bank_code: str,
    prefix: str,
    first_number: int,
    count: int,
    compartment_kind: str,
    capacity_pieces: int,
    width: int = 2,
) -> Row:
    """Generate a run of lockers: ``PREFIX-01`` ... with matching labels.

    The whole run is one transaction: a clash halfway (a code or
    label already present) rolls back every locker in the run, so
    a bank never ends up half-generated.
    """
    bank = active_bank(db, bank_code)
    prefix = v.require_code(prefix, "prefix")
    first = w.require_count(first_number, "first number", 0, 100000)
    count = w.require_count(count, "count", 1, 1000)
    width = w.require_count(width, "number width", 1, 6)
    kind = v.require_choice(compartment_kind, COMPARTMENT_KINDS, "compartment kind")
    capacity = w.require_count(capacity_pieces, "capacity pieces", 1, 1000)
    codes: list[str] = []
    for offset in range(count):
        number = first + offset
        label = f"{prefix}-{number:0{width}d}"
        _insert_locker(db, bank, label, label, kind, capacity)
        codes.append(label)
    db.audit(
        actor,
        "locker.generate",
        "locker_bank",
        int(bank["id"]),
        {"bank": bank_code, "count": count, "first": codes[0], "last": codes[-1]},
    )
    return {
        "bank_code": bank_code,
        "generated": count,
        "first_code": codes[0],
        "last_code": codes[-1],
        "compartment_kind": kind,
    }


def get_locker(db: Database, code: str) -> Row:
    return fetch_by_code(db, _LOCKER_SELECT + " WHERE l.code = ?", code, "locker", "locker code")


def list_lockers(
    db: Database,
    bank_code: str | None = None,
    status: str | None = None,
    compartment_kind: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, LOCKER_STATUSES)
    if compartment_kind is not None:
        compartment_kind = v.require_choice(compartment_kind, COMPARTMENT_KINDS, "compartment kind")
    if bank_code is not None:
        get_bank(db, bank_code)
    return list_select(
        db,
        _LOCKER_SELECT,
        "l.code",
        limit,
        ("b.code", bank_code),
        ("l.status", status),
        ("l.compartment_kind", compartment_kind),
    )


@mutation
def set_locker_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Take a locker out of service, return it, or retire it.

    An assigned locker cannot move directly: release the assignment
    first, so the wearer is never silently evicted.
    """
    status = v.require_choice(status, LOCKER_STATUSES, "status")
    locker = get_locker(db, code)
    check_transition(str(locker["status"]), status, _LOCKER_TRANSITIONS, "locker", code)
    db.execute("UPDATE lockers SET status = ? WHERE id = ?", (status, locker["id"]))
    db.audit(
        actor,
        "locker.status",
        "locker",
        int(locker["id"]),
        {"code": code, "from": locker["status"], "to": status},
    )
    return get_locker(db, code)
