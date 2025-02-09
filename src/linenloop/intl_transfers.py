"""Cross-border stock transfers between plants in different countries.

A transfer is created in ``draft`` with its lane (origin/destination
plant and country) and ship date; both plants must hold an assignment
placing them in the stated countries on that date, and the countries
must differ -- a same-country move is ordinary stock movement, not a
customs event. Lines name an item, a commodity code, a quantity and
a declared unit value in USD cents. Declaring the transfer prices
every line against the tariff in force on the ship date and
snapshots the rate behind each duty figure; a line with no rate in
force refuses the whole declaration rather than travelling
duty-free by omission. After declaration the lines are frozen.

State machine: draft -> declared -> in_transit -> cleared ->
received, with customs_hold off in_transit (back to cleared, or
rejected), and cancellation only before dispatch. Dispatch needs a
live customs declaration; clearance needs it accepted or released.
Every move is an event row as well as an audit entry.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.intl_common import (
    audit,
    create_row,
    get_row,
    insert_line,
    list_rows,
    require_cents,
    require_quantity,
    stamp,
)
from linenloop.intl_countries import assignment_on, require_active_country
from linenloop.intl_tariffs import require_active_commodity
from linenloop.items import get_item
from linenloop.plants import get_plant

_SELECT = (
    "SELECT x.*, op.code AS origin_plant_code, dp.code AS dest_plant_code,"
    " oc.code AS origin_country_code, dc.code AS dest_country_code"
    " FROM intl_transfers x"
    " JOIN plants op ON op.id = x.origin_plant_id"
    " JOIN plants dp ON dp.id = x.dest_plant_id"
    " JOIN intl_countries oc ON oc.id = x.origin_country_id"
    " JOIN intl_countries dc ON dc.id = x.dest_country_id"
)
STATUSES = (
    "draft",
    "declared",
    "in_transit",
    "customs_hold",
    "cleared",
    "received",
    "rejected",
    "cancelled",
)
TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("declared", "cancelled"),
    "declared": ("in_transit", "cancelled"),
    "in_transit": ("customs_hold", "cleared"),
    "customs_hold": ("cleared", "rejected"),
    "cleared": ("received",),
    "received": (),
    "rejected": (),
    "cancelled": (),
}


@mutation
def create_transfer(
    db: Database,
    actor: str,
    code: str,
    origin_plant: str,
    dest_plant: str,
    origin_country: str,
    dest_country: str,
    ship_on: str,
    expected_on: str,
) -> Row:
    code = v.require_code(code, "transfer code")
    origin_p, dest_p = get_plant(db, origin_plant), get_plant(db, dest_plant)
    if int(origin_p["id"]) == int(dest_p["id"]):
        raise ValidationError("a transfer needs two different plants")
    origin_c = require_active_country(db, origin_country)
    dest_c = require_active_country(db, dest_country)
    if int(origin_c["id"]) == int(dest_c["id"]):
        raise ValidationError(
            "origin and destination countries are the same;"
            " that is domestic stock movement, not a cross-border transfer"
        )
    ship = v.parse_date(ship_on, "ship date")
    expected = v.parse_date(expected_on, "expected date")
    if expected < ship:
        raise ValidationError("expected date must not be before ship date")
    for plant, country, label in (
        (origin_p, origin_c, "origin"),
        (dest_p, dest_c, "destination"),
    ):
        if assignment_on(db, int(plant["id"]), int(country["id"]), ship) is None:
            raise StateError(
                f"{label} plant {plant['code']} holds no assignment in"
                f" {country['code']} on {ship}; assign it before transferring"
            )
    create_row(
        db,
        actor,
        "intl_transfers",
        "intl_transfer",
        "transfer",
        {
            "code": code,
            "origin_plant_id": int(origin_p["id"]),
            "dest_plant_id": int(dest_p["id"]),
            "origin_country_id": int(origin_c["id"]),
            "dest_country_id": int(dest_c["id"]),
            "status": "draft",
            "ship_on": ship.isoformat(),
            "expected_on": expected.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "lane": f"{origin_country}->{dest_country}"},
    )
    return get_transfer(db, code)


def get_transfer(db: Database, code: str) -> Row:
    row = get_row(db, _SELECT, code, "transfer")
    row["lines"] = transfer_lines(db, int(row["id"]))
    row["events"] = db.query(
        "SELECT from_status, to_status, actor, on_date, note"
        " FROM intl_transfer_events WHERE transfer_id = ? ORDER BY id",
        (row["id"],),
    )
    return row


def transfer_lines(db: Database, transfer_id: int) -> list[Row]:
    return db.query(
        "SELECT l.*, i.code AS item_code, k.code AS commodity_code,"
        " t.code AS tariff_code FROM intl_transfer_lines l"
        " JOIN items i ON i.id = l.item_id"
        " JOIN intl_commodity_codes k ON k.id = l.commodity_id"
        " LEFT JOIN intl_tariff_rates t ON t.id = l.tariff_rate_id"
        " WHERE l.transfer_id = ? ORDER BY l.id",
        (transfer_id,),
    )


def list_transfers(
    db: Database,
    status: str | None = None,
    dest_country: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, STATUSES)
    dest_id: int | None = None
    if dest_country:
        from linenloop.intl_countries import get_country

        dest_id = int(get_country(db, dest_country)["id"])
    return list_rows(
        db,
        _SELECT,
        "x.ship_on, x.code",
        limit,
        ("x.status", cleaned),
        ("x.dest_country_id", dest_id),
    )


def refresh_totals(db: Database, transfer_id: int) -> None:
    db.execute(
        "UPDATE intl_transfers SET"
        " pieces = COALESCE((SELECT SUM(quantity) FROM intl_transfer_lines"
        "   WHERE transfer_id = ?), 0),"
        " declared_cents = COALESCE((SELECT SUM(declared_cents)"
        "   FROM intl_transfer_lines WHERE transfer_id = ?), 0),"
        " duty_cents = COALESCE((SELECT SUM(duty_cents) FROM intl_transfer_lines"
        "   WHERE transfer_id = ?), 0),"
        " weight_grams = COALESCE((SELECT SUM(weight_grams)"
        "   FROM intl_transfer_lines WHERE transfer_id = ?), 0)"
        " WHERE id = ?",
        (transfer_id, transfer_id, transfer_id, transfer_id, transfer_id),
    )


@mutation
def add_transfer_line(
    db: Database,
    actor: str,
    code: str,
    item_code: str,
    commodity: str,
    quantity: int,
    unit_value_cents: int,
) -> Row:
    transfer = get_transfer(db, code)
    if transfer["status"] != "draft":
        raise StateError(f"transfer {code} is {transfer['status']}; lines freeze at declaration")
    item = get_item(db, item_code)
    goods = require_active_commodity(db, commodity)
    qty = require_quantity(quantity)
    unit_value = require_cents(unit_value_cents, "unit value cents", minimum=1)
    duplicate = db.query_one(
        "SELECT id FROM intl_transfer_lines WHERE transfer_id = ?"
        " AND item_id = ? AND commodity_id = ?",
        (transfer["id"], item["id"], goods["id"]),
    )
    if duplicate:
        raise ConflictError(
            f"transfer {code} already has a line for {item_code} under {commodity};"
            " combine the quantities instead of splitting the declaration"
        )
    insert_line(
        db,
        "intl_transfer_lines",
        {
            "transfer_id": int(transfer["id"]),
            "item_id": int(item["id"]),
            "commodity_id": int(goods["id"]),
            "quantity": qty,
            "unit_value_cents": unit_value,
            "declared_cents": qty * unit_value,
            "weight_grams": qty * int(item["weight_grams"]),
        },
    )
    refresh_totals(db, int(transfer["id"]))
    audit(
        db,
        actor,
        "intl_transfer.line",
        "intl_transfer",
        int(transfer["id"]),
        {"code": code, "item": item_code, "commodity": commodity, "quantity": qty},
    )
    return get_transfer(db, code)
