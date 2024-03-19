"""Cross-dock sortation and shipment flow.

Lines declare what is expected per item before receipt. Sorting
records pieces into named bins; damaged pieces are declared in the
same breath so sorted + damaged can never exceed expected, and a
shipment stages only when every line is fully accounted for.
Loading is capped by what was sorted, departure by what was
loaded, and a route-bound shipment additionally by the route
vehicle's piece and weight capacity across every shipment loading
onto it. Dwell is stamped at departure against the lane target.
"""

from __future__ import annotations

from linenloop import crossdock
from linenloop import supply_common as sc
from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError


def _line(db: Database, shipment_id: int, item_code: str) -> Row:
    item = sc.item_ref(db, item_code, active=False)
    row = db.query_one(
        "SELECT l.*, i.code AS item_code FROM crossdock_lines l"
        " JOIN items i ON i.id = l.item_id WHERE l.shipment_id = ? AND l.item_id = ?",
        (shipment_id, item["id"]),
    )
    if row is None:
        raise ConflictError(f"shipment has no line for item {item_code}")
    return row


def list_lines(db: Database, shipment_code: str) -> list[Row]:
    shipment = crossdock.get_shipment(db, shipment_code)
    return db.query(
        "SELECT l.*, i.code AS item_code FROM crossdock_lines l"
        " JOIN items i ON i.id = l.item_id WHERE l.shipment_id = ? ORDER BY i.code",
        (shipment["id"],),
    )


@mutation
def add_line(
    db: Database, actor: str, shipment_code: str, item_code: str, quantity_expected: int
) -> Row:
    shipment = crossdock.get_shipment(db, shipment_code)
    if shipment["status"] != "expected":
        raise StateError(
            f"shipment {shipment_code} is {shipment['status']}; lines declare before receipt"
        )
    item = sc.item_ref(db, item_code)
    quantity = sc.require_quantity(quantity_expected, "quantity expected", 1, 1_000_000)
    existing = db.query_one(
        "SELECT id FROM crossdock_lines WHERE shipment_id = ? AND item_id = ?",
        (shipment["id"], item["id"]),
    )
    if existing is not None:
        raise ConflictError(f"shipment {shipment_code} already has a line for {item_code}")
    db.execute(
        "INSERT INTO crossdock_lines (shipment_id, item_id, quantity_expected) VALUES (?, ?, ?)",
        (shipment["id"], item["id"], quantity),
    )
    db.audit(
        actor,
        "crossdock_shipment.line",
        "crossdock_shipment",
        int(shipment["id"]),
        {"code": shipment_code, "item": item_code, "quantity": quantity},
    )
    return _line(db, int(shipment["id"]), item_code)


@mutation
def record_sort(
    db: Database,
    actor: str,
    shipment_code: str,
    item_code: str,
    bin_code: str,
    quantity: int,
    damaged_quantity: int,
    at: str,
) -> Row:
    shipment = crossdock.get_shipment(db, shipment_code)
    if shipment["status"] not in ("received", "sorting"):
        raise StateError(
            f"shipment {shipment_code} is {shipment['status']}; sorting needs received"
        )
    quantity = sc.require_quantity(quantity, "quantity", 0, 1_000_000)
    damaged = sc.require_quantity(damaged_quantity, "damaged quantity", 0, 1_000_000)
    if quantity == 0 and damaged == 0:
        raise ConflictError("a sort records sorted pieces, damaged pieces, or both")
    bin_code = v.require_code(bin_code, "bin code")
    moment = sc.parse_moment(at, "at")
    received = sc.parse_moment(str(shipment["received_at"]), "received at")
    if moment < received:
        raise ConflictError("sorting cannot precede receipt")
    line = _line(db, int(shipment["id"]), item_code)
    accounted = int(line["quantity_sorted"]) + int(line["quantity_damaged"])
    if accounted + quantity + damaged > int(line["quantity_expected"]):
        raise ConflictError(
            f"line {item_code} expects {line['quantity_expected']}; {accounted} are"
            f" accounted for and this adds {quantity + damaged}"
        )
    if quantity:
        db.execute(
            "INSERT INTO crossdock_sorts (line_id, bin_code, quantity, sorted_at, actor)"
            " VALUES (?, ?, ?, ?, ?)",
            (line["id"], bin_code, quantity, sc.format_moment(moment), actor),
        )
    db.execute(
        "UPDATE crossdock_lines SET quantity_sorted = quantity_sorted + ?,"
        " quantity_damaged = quantity_damaged + ? WHERE id = ?",
        (quantity, damaged, line["id"]),
    )
    if shipment["status"] == "received":
        db.execute(
            "UPDATE crossdock_shipments SET status = 'sorting', sorting_started_at = ?"
            " WHERE id = ?",
            (sc.format_moment(moment), shipment["id"]),
        )
    db.audit(
        actor,
        "crossdock_shipment.sort",
        "crossdock_shipment",
        int(shipment["id"]),
        {
            "code": shipment_code,
            "item": item_code,
            "bin": bin_code,
            "quantity": quantity,
            "damaged": damaged,
        },
    )
    return _line(db, int(shipment["id"]), item_code)


@mutation
def load_line(
    db: Database, actor: str, shipment_code: str, item_code: str, quantity: int, at: str
) -> Row:
    shipment = crossdock.get_shipment(db, shipment_code)
    if shipment["status"] not in ("staged", "loading"):
        raise StateError(f"shipment {shipment_code} is {shipment['status']}; loading needs staged")
    quantity = sc.require_quantity(quantity, "quantity", 1, 1_000_000)
    moment = sc.parse_moment(at, "at")
    staged = sc.parse_moment(str(shipment["staged_at"]), "staged at")
    if moment < staged:
        raise ConflictError("loading cannot precede staging")
    line = _line(db, int(shipment["id"]), item_code)
    if int(line["quantity_loaded"]) + quantity > int(line["quantity_sorted"]):
        raise ConflictError(
            f"line {item_code} sorted {line['quantity_sorted']};"
            f" {line['quantity_loaded']} are loaded and this adds {quantity}"
        )
    db.execute(
        "UPDATE crossdock_lines SET quantity_loaded = quantity_loaded + ? WHERE id = ?",
        (quantity, line["id"]),
    )
    if shipment["status"] == "staged":
        db.execute(
            "UPDATE crossdock_shipments SET status = 'loading', loaded_at = ? WHERE id = ?",
            (sc.format_moment(moment), shipment["id"]),
        )
    db.audit(
        actor,
        "crossdock_shipment.load",
        "crossdock_shipment",
        int(shipment["id"]),
        {"code": shipment_code, "item": item_code, "quantity": quantity},
    )
    return _line(db, int(shipment["id"]), item_code)
