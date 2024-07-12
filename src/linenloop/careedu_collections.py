"""Collections: bags in, segregation enforced, pieces accounted.

A collection is one bag (or house batch) taken in with a stated
piece count, weight and segregation stream. The stream needs an
active rule, the weight must fit bag and rule ceilings, infectious
work arrives double-bagged, and a line's stream may be escalated
into the collection's but never mixed down.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.careedu_common import (
    SEGREGATION_RANK,
    SEGREGATIONS,
    fetch_coded,
    fetch_institution,
    fetch_person,
    insert_coded,
    insert_row,
    require_active,
    require_flag,
    require_strict_int,
    row_by_id,
    set_coded_status,
)
from linenloop.careedu_garments import GARMENT_CATEGORIES, get_garment
from linenloop.careedu_institutions import rule_for
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError
from linenloop.records import list_child_rows, list_select

COLLECTION_STATUSES = (
    "collected",
    "in_process",
    "ready",
    "held",
    "returned",
    "cancelled",
)
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "collected": ("in_process", "held", "cancelled"),
    "in_process": ("ready", "held"),
    "ready": ("returned", "held"),
    "held": ("in_process", "ready", "cancelled"),
    "returned": (),
    "cancelled": (),
}
_SELECT = (
    "SELECT c.*, i.code AS institution_code, p.code AS person_code, b.code AS bag_code,"
    " COALESCE((SELECT SUM(pieces_returned) FROM careedu_handovers h"
    " WHERE h.collection_id = c.id AND h.status = 'completed'), 0) AS pieces_returned"
    " FROM careedu_collections c JOIN careedu_institutions i ON i.id = c.institution_id"
    " LEFT JOIN careedu_people p ON p.id = c.person_id"
    " LEFT JOIN careedu_bags b ON b.id = c.bag_id"
)


@mutation
def add_collection(
    db: Database,
    actor: str,
    code: str,
    institution_code: str,
    person_code: str,
    bag_code: str,
    segregation: str,
    pieces: int,
    weight_grams: int,
    double_bagged: int,
    collected_on: str,
    due_on: str,
) -> Row:
    """Take in one collection, checking owner, bag, rule and dates together."""
    code = v.require_code(code)
    institution = fetch_institution(db, institution_code)
    require_active(institution, "institution", institution_code)
    stream = v.require_choice(segregation, SEGREGATIONS, "segregation")
    rule = rule_for(db, int(institution["id"]), stream)
    weight = require_strict_int(weight_grams, "weight grams", 1, 10000000)
    if weight > int(rule["max_load_grams"]):
        raise ConflictError(
            f"weight {weight}g exceeds the {stream} rule ceiling {rule['max_load_grams']}g"
        )
    bagged = require_flag(double_bagged, "double bagged")
    if int(rule["double_bag_required"]) and not bagged:
        raise ConflictError(f"{stream} collections at {institution_code} must be double-bagged")
    person_id: int | None = None
    if person_code:
        person = fetch_person(db, person_code)
        require_active(person, "person", person_code)
        if int(person["institution_id"]) != int(institution["id"]):
            raise ConflictError(f"person {person_code} is not at institution {institution_code}")
        person_id = int(person["id"])
    bag_id: int | None = None
    if bag_code:
        bag = fetch_coded(db, "careedu_bags", bag_code, "bag")
        if str(bag["status"]) != "in_service":
            raise ConflictError(f"bag {bag_code} is {bag['status']}, not in service")
        if person_id is None or int(bag["person_id"]) != person_id:
            raise ConflictError(f"bag {bag_code} does not belong to person {person_code}")
        if str(bag["segregation"]) != stream:
            raise ConflictError(f"bag {bag_code} is a {bag['segregation']} bag, not {stream}")
        if weight > int(bag["capacity_grams"]):
            raise ConflictError(
                f"weight {weight}g exceeds bag {bag_code} capacity {bag['capacity_grams']}g"
            )
        bag_id = int(bag["id"])
    collected = v.parse_date(collected_on, "collected date")
    due = v.parse_date(due_on, "due date")
    if due < collected:
        raise ConflictError("due date must not be before the collected date")
    insert_coded(
        db,
        actor,
        "careedu_collections",
        "careedu_collection",
        code,
        {
            "institution_id": int(institution["id"]),
            "person_id": person_id,
            "bag_id": bag_id,
            "segregation": stream,
            "pieces": require_strict_int(pieces, "pieces", 1, 100000),
            "weight_grams": weight,
            "double_bagged": bagged,
            "collected_on": collected.isoformat(),
            "due_on": due.isoformat(),
        },
    )
    return get_collection(db, code)


def get_collection(db: Database, code: str) -> Row:
    row = fetch_coded(db, "careedu_collections", code, "collection", _SELECT + " WHERE c.code = ?")
    row["pieces_outstanding"] = int(row["pieces"]) - int(row["pieces_returned"])
    return row


def list_collections(
    db: Database,
    institution_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    institution_id = (
        int(fetch_institution(db, institution_code)["id"]) if institution_code else None
    )
    checked = v.check_listing(limit, status, COLLECTION_STATUSES)
    rows = list_select(
        db,
        _SELECT,
        "c.due_on, c.code",
        limit,
        ("c.status", checked),
        ("c.institution_id", institution_id),
    )
    for row in rows:
        row["pieces_outstanding"] = int(row["pieces"]) - int(row["pieces_returned"])
    return rows


@mutation
def set_collection_status(db: Database, actor: str, code: str, status: str, on: str) -> Row:
    """Move a collection; ``returned`` here needs every piece accounted.

    Partial returns go through safeguarding handovers, which count
    pieces; this direct move is for house batches with no named
    owner, and refuses while pieces are outstanding.
    """
    day = v.parse_date(on, "status date")
    collection = get_collection(db, code)
    target = v.require_choice(status, COLLECTION_STATUSES, "status")
    if target == "returned" and int(collection["pieces_outstanding"]) > 0:
        if collection["person_id"] is not None:
            raise ConflictError(
                f"collection {code} has {collection['pieces_outstanding']} piece(s)"
                " outstanding; return resident property through a handover"
            )
        raise ConflictError(f"collection {code} still has pieces outstanding")
    extra = {"returned_on": day.isoformat()} if target == "returned" else None
    set_coded_status(
        db,
        actor,
        "careedu_collections",
        "careedu_collection",
        code,
        target,
        COLLECTION_STATUSES,
        _TRANSITIONS,
        extra=extra,
    )
    return get_collection(db, code)


@mutation
def add_collection_item(
    db: Database,
    actor: str,
    collection_code: str,
    garment_code: str,
    category: str,
    quantity: int,
    segregation: str,
) -> Row:
    """Name what is inside a collection, garment by garment where labelled.

    A labelled garment must belong to the collection's person, must
    not already be in another open collection, and moves to
    ``in_laundry``. Line quantities may not exceed the stated piece
    count: the count taken at the door is the contract.
    """
    collection = get_collection(db, collection_code)
    if str(collection["status"]) not in ("collected", "in_process"):
        raise ConflictError(
            f"collection {collection_code} is {collection['status']}; items are closed"
        )
    stream = v.require_choice(segregation, SEGREGATIONS, "segregation")
    if SEGREGATION_RANK[stream] > SEGREGATION_RANK[str(collection["segregation"])]:
        raise ConflictError(
            f"a {stream} line cannot travel in a {collection['segregation']} collection;"
            " escalate the collection stream instead"
        )
    qty = require_strict_int(quantity, "quantity", 1, 100000)
    already = db.query_one(
        "SELECT COALESCE(SUM(quantity), 0) AS n FROM careedu_collection_items"
        " WHERE collection_id = ?",
        (collection["id"],),
    )
    counted = int(already["n"]) if already else 0
    if counted + qty > int(collection["pieces"]):
        raise ConflictError(
            f"item lines would count {counted + qty} pieces against {collection['pieces']} stated"
        )
    garment_id: int | None = None
    if garment_code:
        garment = get_garment(db, garment_code)
        if qty != 1:
            raise ConflictError("a labelled garment is one piece; quantity must be 1")
        if collection["person_id"] is None or int(garment["person_id"]) != int(
            collection["person_id"]
        ):
            raise ConflictError(
                f"garment {garment_code} does not belong to the collection's person"
            )
        if str(garment["status"]) == "in_laundry":
            raise ConflictError(f"garment {garment_code} is already in laundry")
        if str(garment["status"]) in ("lost", "retired"):
            raise ConflictError(f"garment {garment_code} is {garment['status']}")
        garment_id = int(garment["id"])
        category = str(garment["category"])
        db.execute("UPDATE careedu_garments SET status = 'in_laundry' WHERE id = ?", (garment_id,))
        db.audit(
            actor,
            "careedu_garment.status",
            "careedu_garment",
            garment_id,
            {"code": garment_code, "from": str(garment["status"]), "to": "in_laundry"},
        )
    row_id = insert_row(
        db,
        actor,
        "careedu_collection_items",
        "careedu_collection_item",
        "careedu_collection.item",
        {
            "collection_id": int(collection["id"]),
            "garment_id": garment_id,
            "category": v.require_choice(category, GARMENT_CATEGORIES, "category"),
            "quantity": qty,
            "segregation": stream,
            "actor": actor,
            "created_at": utc_now(),
        },
        {"collection": collection_code, "quantity": qty},
    )
    return row_by_id(db, "careedu_collection_items", row_id)


def list_collection_items(db: Database, collection_code: str, limit: int = 500) -> list[Row]:
    collection = get_collection(db, collection_code)
    return list_child_rows(
        db, "careedu_collection_items", "collection_id", int(collection["id"]), limit
    )


def overdue_collections(db: Database, as_of: str, limit: int = 500) -> list[Row]:
    """Open collections past their due date, oldest due first."""
    day = v.parse_date(as_of, "as-of date")
    v.require_int(limit, "limit", 1, 10000)
    rows = db.query(
        _SELECT + " WHERE c.status NOT IN ('returned', 'cancelled') AND c.due_on < ?"
        " ORDER BY c.due_on, c.code LIMIT ?",
        (day.isoformat(), limit),
    )
    for row in rows:
        row["pieces_outstanding"] = int(row["pieces"]) - int(row["pieces_returned"])
        row["days_overdue"] = (day - v.parse_date(str(row["due_on"]), "due date")).days
    return rows
