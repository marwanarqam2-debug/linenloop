"""End-of-life textile lots and their fibre composition.

A lot is one physical consignment of retired textile: customer
returns, end-of-contract stock, plant rejects, damage or surplus,
weighed in integer grams with an item count beside it. Its fibre
composition is child rows in basis points, entered while the lot
is ``received`` and frozen by sealing. Sealing is a second-person
act -- the person who booked the lot in does not certify what it
is made of -- and refuses unless the shares sum to exactly 10000,
because every downstream promise (partner share caps, fibre-to-
fibre output, claims) is priced off that composition.

Sealed lots move to ``sorting`` when a sorting run opens and to
``sorted`` when it completes; those moves belong to the sorting
module. Closing a lot demands that every gram of every stream has
been shipped and received, landfill included, so a lot cannot be
filed away with a stream still sitting in the yard. The detail
view allocates the lot total across fibres by largest remainder,
so fibre grams always sum back to the weighed total.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.circular_common import (
    CHILD_TABLES,
    allocate_grams,
    fibre,
    party_code,
    require_bps,
    require_count,
    require_grams,
    source_kind,
)
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    insert_child,
    list_select,
    require_second_person,
    row_by_id,
    stamp,
)

LOT_STATUSES = ("received", "sealed", "sorting", "sorted", "closed")
_LOT_SELECT = "SELECT x.* FROM circular_lots x"


@mutation
def add_lot(
    db: Database,
    actor: str,
    code: str,
    source: str,
    origin_code: str,
    received_on: str,
    total_grams: int,
    item_count: int,
) -> Row:
    code = v.require_code(code, "lot code")
    received = v.parse_date(received_on, "received on")
    create_coded(
        db,
        actor,
        "circular_lots",
        "circular_lot",
        "textile lot",
        {
            "code": code,
            "source_kind": source_kind(source),
            "origin_code": party_code(origin_code, "origin code"),
            "received_on": received.isoformat(),
            "total_grams": require_grams(total_grams, "total grams", 1),
            "item_count": require_count(item_count, "item count", 1),
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "total_grams": total_grams},
    )
    return get_lot(db, code)


def get_lot(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _LOT_SELECT, code, "textile lot")


def list_lots(
    db: Database,
    status: str | None = None,
    source: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, LOT_STATUSES)
    kind = source_kind(source) if source else None
    return list_select(
        db,
        _LOT_SELECT,
        "x.code",
        limit,
        ("x.status", cleaned),
        ("x.source_kind", kind),
    )


def lot_fibres(db: Database, lot_id: int) -> list[Row]:
    """Composition rows in fibre order."""
    return db.query(
        "SELECT fibre_kind, share_bps FROM circular_lot_fibres"
        " WHERE lot_id = ? ORDER BY fibre_kind",
        (lot_id,),
    )


def composition_total_bps(db: Database, lot_id: int) -> int:
    row = db.query_one(
        "SELECT COALESCE(SUM(share_bps), 0) AS total FROM circular_lot_fibres WHERE lot_id = ?",
        (lot_id,),
    )
    return int(row["total"]) if row else 0


def lot_detail(db: Database, code: str) -> Row:
    """One lot with composition and exact per-fibre grams.

    Fibre grams are allocated only once shares sum to 10000; a
    part-entered composition reports its running total instead of
    pretending the missing share is somebody else's problem.
    """
    lot = get_lot(db, code)
    fibres = lot_fibres(db, int(lot["id"]))
    total_bps = sum(int(row["share_bps"]) for row in fibres)
    lot["composition_bps"] = total_bps
    if total_bps == 10000:
        allocated = dict(
            allocate_grams(
                int(lot["total_grams"]),
                [(str(row["fibre_kind"]), int(row["share_bps"])) for row in fibres],
            )
        )
        for row in fibres:
            row["grams"] = allocated[str(row["fibre_kind"])]
    else:
        for row in fibres:
            row["grams"] = 0
    lot["fibres"] = fibres
    shipped = db.query_one(
        "SELECT COALESCE(SUM(grams), 0) AS shipped,"
        " COALESCE(SUM(received_grams), 0) AS received"
        " FROM circular_shipments WHERE lot_id = ? AND status = 'received'",
        (lot["id"],),
    )
    lot["received_shipment_grams"] = int(shipped["shipped"]) if shipped else 0
    lot["partner_received_grams"] = int(shipped["received"]) if shipped else 0
    return lot


@mutation
def add_lot_fibre(db: Database, actor: str, lot_code: str, fibre_kind: str, share_bps: int) -> Row:
    """Declare one fibre's share of a received lot.

    Shares are positive and the running total may never pass
    10000: an over-declared composition is refused at entry, not
    discovered at sealing when the lorry has gone.
    """
    lot = get_lot(db, lot_code)
    if lot["status"] != "received":
        raise StateError(
            f"lot {lot_code} is {lot['status']}; composition is editable only while received"
        )
    kind = fibre(fibre_kind)
    share = v.require_int(require_bps(share_bps, "share bps"), "share bps", 1, 10000)
    existing = db.query_one(
        "SELECT id FROM circular_lot_fibres WHERE lot_id = ? AND fibre_kind = ?",
        (lot["id"], kind),
    )
    if existing:
        raise ConflictError(f"lot {lot_code} already declares {kind}")
    running = composition_total_bps(db, int(lot["id"]))
    if running + share > 10000:
        raise ValidationError(
            f"lot {lot_code} composition would reach {running + share} bps;"
            " shares must sum to exactly 10000"
        )
    row_id = insert_child(
        db,
        "circular_lot_fibres",
        {"lot_id": lot["id"], "fibre_kind": kind, "share_bps": share},
        CHILD_TABLES,
    )
    audit_row(
        db,
        actor,
        "circular_lot.fibre",
        "circular_lot",
        int(lot["id"]),
        {"code": lot_code, "fibre_kind": kind, "share_bps": share},
    )
    row = row_by_id(db, "circular_lot_fibres", row_id)
    row["lot_code"] = lot_code
    row["composition_bps"] = running + share
    return row


@mutation
def seal_lot(db: Database, actor: str, code: str, on: str) -> Row:
    """Seal a lot's composition, second person, summing to 10000."""
    lot = get_lot(db, code)
    if lot["status"] != "received":
        raise StateError(f"lot {code} is {lot['status']}, not received")
    require_second_person(actor, str(lot["created_by"]), f"sealing lot {code}")
    day = v.parse_date(on, "sealed on")
    if day.isoformat() < str(lot["received_on"]):
        raise ValidationError(f"sealed on must not be before received on ({lot['received_on']})")
    total = composition_total_bps(db, int(lot["id"]))
    if total != 10000:
        raise ValidationError(
            f"lot {code} composition sums to {total} bps; sealing needs exactly 10000"
        )
    db.execute(
        "UPDATE circular_lots SET status = 'sealed', sealed_by = ?, sealed_on = ? WHERE id = ?",
        (actor, day.isoformat(), lot["id"]),
    )
    audit_row(
        db,
        actor,
        "circular_lot.seal",
        "circular_lot",
        int(lot["id"]),
        {"code": code, "sealed_on": day.isoformat()},
    )
    return lot_detail(db, code)


@mutation
def close_lot(db: Database, actor: str, code: str, on: str) -> Row:
    """Close a sorted lot once every stream gram has been received.

    Shipped grams across received shipments must equal the lot
    total exactly -- reuse, recycle, downcycle and landfill all
    accounted for at a partner -- or the lot stays open with the
    shortfall named.
    """
    lot = get_lot(db, code)
    if lot["status"] != "sorted":
        raise StateError(f"lot {code} is {lot['status']}, not sorted")
    day = v.parse_date(on, "closed on")
    row = db.query_one(
        "SELECT COALESCE(SUM(grams), 0) AS total FROM circular_shipments"
        " WHERE lot_id = ? AND status = 'received'",
        (lot["id"],),
    )
    received = int(row["total"]) if row else 0
    if received != int(lot["total_grams"]):
        raise StateError(
            f"lot {code} has {received} of {lot['total_grams']} grams received"
            " at partners; every stream must land before closing"
        )
    db.execute(
        "UPDATE circular_lots SET status = 'closed', closed_on = ? WHERE id = ?",
        (day.isoformat(), lot["id"]),
    )
    audit_row(
        db,
        actor,
        "circular_lot.close",
        "circular_lot",
        int(lot["id"]),
        {"code": code, "closed_on": day.isoformat()},
    )
    return lot_detail(db, code)
