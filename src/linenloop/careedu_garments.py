"""Personal bags and named garments.

A bag belongs to exactly one person and carries a segregation class;
a named garment is a label-coded piece tracked to that person, which
is what makes "Mrs X's cardigan" answerable without storing Mrs X.
Uniform fitting and wearer profiles already exist in workwear; this
module deliberately does not duplicate sizing, only ownership.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.careedu_common import (
    SEGREGATIONS,
    fetch_coded,
    fetch_person,
    insert_coded,
    require_active,
    require_cents,
    require_strict_int,
    set_coded_status,
)
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError
from linenloop.items import get_item
from linenloop.records import list_select

BAG_KINDS = ("personal", "sports", "boarding", "household")
BAG_STATUSES = ("in_service", "retired", "lost")
GARMENT_CATEGORIES = (
    "daywear",
    "nightwear",
    "underwear",
    "sports_kit",
    "uniform",
    "bedding",
    "towel",
    "other",
)
GARMENT_STATUSES = ("registered", "in_laundry", "returned", "lost", "retired")
_GARMENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "registered": ("in_laundry", "lost", "retired"),
    "in_laundry": ("returned", "lost"),
    "returned": ("in_laundry", "lost", "retired"),
    "lost": ("registered", "retired"),
    "retired": (),
}
_BAG_SELECT = (
    "SELECT b.*, p.code AS person_code FROM careedu_bags b"
    " JOIN careedu_people p ON p.id = b.person_id"
)
_GARMENT_SELECT = (
    "SELECT g.*, p.code AS person_code, b.code AS bag_code, it.code AS item_code"
    " FROM careedu_garments g JOIN careedu_people p ON p.id = g.person_id"
    " LEFT JOIN careedu_bags b ON b.id = g.bag_id"
    " LEFT JOIN items it ON it.id = g.item_id"
)


@mutation
def add_bag(
    db: Database,
    actor: str,
    code: str,
    person_code: str,
    kind: str,
    segregation: str,
    capacity_grams: int,
) -> Row:
    code = v.require_code(code)
    person = fetch_person(db, person_code)
    require_active(person, "person", person_code)
    insert_coded(
        db,
        actor,
        "careedu_bags",
        "careedu_bag",
        code,
        {
            "person_id": int(person["id"]),
            "kind": v.require_choice(kind, BAG_KINDS, "bag kind"),
            "segregation": v.require_choice(segregation, SEGREGATIONS, "segregation"),
            "capacity_grams": require_strict_int(capacity_grams, "capacity grams", 1, 100000),
        },
    )
    return fetch_coded(db, "careedu_bags", code, "bag", _BAG_SELECT + " WHERE b.code = ?")


def list_bags(
    db: Database, person_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    person_id = int(fetch_person(db, person_code)["id"]) if person_code else None
    checked = v.check_listing(limit, status, BAG_STATUSES)
    return list_select(
        db, _BAG_SELECT, "b.code", limit, ("b.status", checked), ("b.person_id", person_id)
    )


@mutation
def add_garment(
    db: Database,
    actor: str,
    code: str,
    person_code: str,
    bag_code: str,
    item_code: str,
    category: str,
    label_code: str,
    replacement_cents: int,
) -> Row:
    """Register a named garment: one label, one owner, optional bag/item.

    The label code is globally unique -- two garments answering to one
    label is how resident property gets mixed up, so it conflicts.
    """
    code = v.require_code(code)
    person = fetch_person(db, person_code)
    require_active(person, "person", person_code)
    bag_id: int | None = None
    if bag_code:
        bag = fetch_coded(db, "careedu_bags", bag_code, "bag")
        if int(bag["person_id"]) != int(person["id"]):
            raise ConflictError(f"bag {bag_code} does not belong to person {person_code}")
        bag_id = int(bag["id"])
    item_id = int(get_item(db, item_code)["id"]) if item_code else None
    label = v.require_code(label_code, "label code")
    clash = db.query_one("SELECT code FROM careedu_garments WHERE label_code = ?", (label,))
    if clash:
        raise ConflictError(f"label code {label} already names garment {clash['code']}")
    insert_coded(
        db,
        actor,
        "careedu_garments",
        "careedu_garment",
        code,
        {
            "person_id": int(person["id"]),
            "bag_id": bag_id,
            "item_id": item_id,
            "category": v.require_choice(category, GARMENT_CATEGORIES, "garment category"),
            "label_code": label,
            "replacement_cents": require_cents(replacement_cents, "replacement", minimum=0),
        },
    )
    return get_garment(db, code)


def get_garment(db: Database, code: str) -> Row:
    return fetch_coded(
        db, "careedu_garments", code, "garment", _GARMENT_SELECT + " WHERE g.code = ?"
    )


def list_garments(
    db: Database, person_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    person_id = int(fetch_person(db, person_code)["id"]) if person_code else None
    checked = v.check_listing(limit, status, GARMENT_STATUSES)
    return list_select(
        db, _GARMENT_SELECT, "g.code", limit, ("g.status", checked), ("g.person_id", person_id)
    )


@mutation
def set_garment_status(db: Database, actor: str, code: str, status: str) -> Row:
    set_coded_status(
        db,
        actor,
        "careedu_garments",
        "careedu_garment",
        code,
        status,
        GARMENT_STATUSES,
        _GARMENT_TRANSITIONS,
    )
    return get_garment(db, code)
