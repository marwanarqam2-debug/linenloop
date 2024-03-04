"""Returns intakes: a counted batch of returned linen at a centre.

An intake declares its pieces up front, is checked against the
centre's daily grading capacity, and must be counted before it can
be graded: the operator's counted total, the per-item lines and
the declared total are three numbers that must reconcile, with the
variance shown rather than absorbed. Sources are explicit --
customer return (optionally on a delivery), supplier reject,
cross-dock damage, or plant reject -- and each carries exactly its
own reference, so yield can be attributed to where the linen
actually came from.
"""

from __future__ import annotations

from linenloop import crossdock, returns_centres
from linenloop import supply_common as sc
from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.records import ensure_new_code, fetch_by_code, list_select

SOURCE_KINDS = (
    "customer_return",
    "supplier_reject",
    "crossdock_damage",
    "plant_reject",
)
INTAKE_STATUSES = (
    "received",
    "counted",
    "grading",
    "graded",
    "dispositioned",
    "closed",
    "cancelled",
)

_SELECT = (
    "SELECT i.*, c.code AS centre_code, p.code AS plant_code,"
    " cu.code AS customer_code, s.code AS supplier_code,"
    " d.code AS delivery_code, sh.code AS crossdock_shipment_code,"
    " COALESCE((SELECT SUM(quantity_received) FROM returns_lines"
    "   WHERE intake_id = i.id), 0) AS line_pieces"
    " FROM returns_intakes i"
    " JOIN returns_centres c ON c.id = i.centre_id"
    " JOIN plants p ON p.id = c.plant_id"
    " LEFT JOIN customers cu ON cu.id = i.customer_id"
    " LEFT JOIN suppliers s ON s.id = i.supplier_id"
    " LEFT JOIN deliveries d ON d.id = i.delivery_id"
    " LEFT JOIN crossdock_shipments sh ON sh.id = i.crossdock_shipment_id"
)


def get_intake(db: Database, code: str) -> Row:
    row = fetch_by_code(db, f"{_SELECT} WHERE i.code = ?", code, "returns intake", "intake code")
    counted = row["counted_pieces"]
    row["variance_pieces"] = (
        int(counted) - int(row["declared_pieces"]) if counted is not None else None
    )
    return row


def list_intakes(
    db: Database,
    centre_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, INTAKE_STATUSES)
    if centre_code is not None:
        returns_centres.get_centre(db, centre_code)
    rows = list_select(
        db,
        _SELECT,
        "i.received_at, i.code",
        limit,
        ("c.code", centre_code),
        ("i.status", status),
    )
    for row in rows:
        counted = row["counted_pieces"]
        row["variance_pieces"] = (
            int(counted) - int(row["declared_pieces"]) if counted is not None else None
        )
    return rows


@mutation
def open_intake(
    db: Database,
    actor: str,
    code: str,
    centre_code: str,
    source_kind: str,
    received_at: str,
    declared_pieces: int,
    customer_code: str | None = None,
    supplier_code: str | None = None,
    delivery_code: str | None = None,
    crossdock_shipment_code: str | None = None,
) -> Row:
    code = v.require_code(code, "intake code")
    centre = returns_centres.get_centre(db, centre_code)
    if centre["status"] != "active":
        raise StateError(f"returns centre {centre_code} is {centre['status']}")
    source_kind = v.require_choice(source_kind, SOURCE_KINDS, "source kind")
    customer = sc.customer_ref(db, customer_code, active=False) if customer_code else None
    supplier = sc.supplier_ref(db, supplier_code, active=False) if supplier_code else None
    delivery = sc.delivery_ref(db, delivery_code) if delivery_code else None
    shipment = (
        crossdock.get_shipment(db, crossdock_shipment_code) if crossdock_shipment_code else None
    )
    expected = {
        "customer_return": ("customer", customer),
        "supplier_reject": ("supplier", supplier),
        "crossdock_damage": ("cross-dock shipment", shipment),
        "plant_reject": (None, None),
    }[source_kind]
    if expected[0] is not None and expected[1] is None:
        raise ConflictError(f"a {source_kind} intake needs a {expected[0]}")
    if source_kind == "plant_reject" and (customer or supplier or shipment):
        raise ConflictError("a plant reject carries no customer, supplier or shipment")
    if delivery is not None:
        if source_kind != "customer_return" or customer is None:
            raise ConflictError("a delivery reference belongs on a customer return")
        contract = db.query_one(
            "SELECT customer_id FROM contracts WHERE id = ?", (delivery["contract_id"],)
        )
        if contract is None or int(contract["customer_id"]) != int(customer["id"]):
            raise ConflictError(f"delivery {delivery_code} is not for customer {customer_code}")
    received = sc.parse_moment(received_at, "received at")
    declared = sc.require_quantity(declared_pieces, "declared pieces", 1, 1_000_000)
    day = received.date().isoformat()
    used = db.query_one(
        "SELECT COALESCE(SUM(declared_pieces), 0) AS n FROM returns_intakes"
        " WHERE centre_id = ? AND status != 'cancelled'"
        " AND substr(received_at, 1, 10) = ?",
        (centre["id"], day),
    )
    already = int(used["n"]) if used else 0
    if already + declared > int(centre["daily_capacity_pieces"]):
        raise ConflictError(
            f"returns centre {centre_code} grades {centre['daily_capacity_pieces']}"
            f" pieces a day; {already} are declared on {day} and this adds {declared}"
        )
    ensure_new_code(db, "returns_intakes", code, "returns intake")
    cursor = db.execute(
        "INSERT INTO returns_intakes (code, centre_id, source_kind, customer_id,"
        " supplier_id, delivery_id, crossdock_shipment_id, received_at,"
        " declared_pieces, created_by, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            centre["id"],
            source_kind,
            sc.optional_ref_id(customer),
            sc.optional_ref_id(supplier),
            sc.optional_ref_id(delivery),
            sc.optional_ref_id(shipment),
            sc.format_moment(received),
            declared,
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "returns_intake.open",
        "returns_intake",
        int(cursor.lastrowid or 0),
        {"code": code, "centre": centre_code},
    )
    return get_intake(db, code)


def list_lines(db: Database, intake_code: str) -> list[Row]:
    intake = get_intake(db, intake_code)
    return db.query(
        "SELECT l.*, i.code AS item_code FROM returns_lines l"
        " JOIN items i ON i.id = l.item_id WHERE l.intake_id = ? ORDER BY i.code",
        (intake["id"],),
    )


@mutation
def add_line(
    db: Database, actor: str, intake_code: str, item_code: str, quantity_received: int
) -> Row:
    intake = get_intake(db, intake_code)
    if intake["status"] != "received":
        raise StateError(
            f"intake {intake_code} is {intake['status']}; lines declare before counting"
        )
    item = sc.item_ref(db, item_code, active=False)
    quantity = sc.require_quantity(quantity_received, "quantity received", 1, 1_000_000)
    existing = db.query_one(
        "SELECT id FROM returns_lines WHERE intake_id = ? AND item_id = ?",
        (intake["id"], item["id"]),
    )
    if existing is not None:
        raise ConflictError(f"intake {intake_code} already has a line for {item_code}")
    db.execute(
        "INSERT INTO returns_lines (intake_id, item_id, quantity_received) VALUES (?, ?, ?)",
        (intake["id"], item["id"], quantity),
    )
    db.audit(
        actor,
        "returns_intake.line",
        "returns_intake",
        int(intake["id"]),
        {"code": intake_code, "item": item_code, "quantity": quantity},
    )
    return get_intake(db, intake_code)


@mutation
def count_intake(db: Database, actor: str, code: str, counted_pieces: int, at: str) -> Row:
    intake = get_intake(db, code)
    if intake["status"] != "received":
        raise StateError(f"intake {code} is {intake['status']}; counting needs received")
    counted = sc.require_quantity(counted_pieces, "counted pieces", 0, 1_000_000)
    moment = sc.parse_moment(at, "at")
    received = sc.parse_moment(str(intake["received_at"]), "received at")
    if moment < received:
        raise ConflictError("counting cannot precede receipt")
    if not list_lines(db, code):
        raise ConflictError(f"intake {code} has no lines; declare what came back")
    db.execute(
        "UPDATE returns_intakes SET status = 'counted', counted_pieces = ?,"
        " counted_at = ? WHERE id = ?",
        (counted, sc.format_moment(moment), intake["id"]),
    )
    db.audit(
        actor,
        "returns_intake.count",
        "returns_intake",
        int(intake["id"]),
        {
            "code": code,
            "counted": counted,
            "variance": counted - int(intake["declared_pieces"]),
        },
    )
    return get_intake(db, code)
