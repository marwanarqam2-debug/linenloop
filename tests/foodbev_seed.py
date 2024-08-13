"""Shared seeding for the food-and-beverage tests, in one place.

Everything seeds through domain creators -- customers, sites, items,
wearers, programmes, groups -- so statuses and derived par are the
ones production code produces. The arithmetic the tests assert is
then exact: PROG-1 at 100 covers, 3 par days, lines tablecloth
500 milli/cover +10% buffer (par 165), napkin 1500 milli (par 450),
kitchen cloth 800 milli +5% (par 252); daily cost
165x120 + 450x25 + 252x40 = 41130 cents. PROG-2 at 50 covers,
2 par days: par 50 + 100, daily cost 8500 cents.
"""

from __future__ import annotations

from conftest import ACTOR, make_customer_site, make_item
from linenloop import fb_chef, fb_groups, fb_hygiene, fb_programmes
from linenloop.db import Database, Row
from linenloop.uniforms import add_wearer


def seed_items(db: Database) -> None:
    make_item(db, "TBL-1", "Tablecloth", 120, 3000, category="tablecloth")
    make_item(db, "NAP-1", "Napkin", 25, 600, category="napkin")
    make_item(db, "KIT-1", "Kitchen cloth", 40, 900, category="towel")
    make_item(db, "JKT-1", "Chef jacket", 350, 8000, category="uniform", size_label="M")


def seed_restaurant(db: Database) -> None:
    """RST-01/main and RST-02/north with the four catalogue items."""
    make_customer_site(
        db,
        code="RST-01",
        name="Bistro One",
        kind="restaurant",
        site="main",
        site_name="Bistro One main",
    )
    make_customer_site(
        db,
        code="RST-02",
        name="Bistro Two",
        kind="restaurant",
        site="north",
        site_name="Bistro Two north",
    )
    seed_items(db)


def make_programme(
    db: Database,
    code: str = "PROG-1",
    customer: str = "RST-01",
    site: str = "main",
    covers: int = 100,
    activate: bool = True,
) -> Row:
    """PROG-1 shape (see module docstring) unless covers overridden."""
    fb_programmes.add_programme(
        db,
        ACTOR,
        code,
        customer,
        site,
        f"{code} daily service",
        "casual",
        covers,
        3,
        "mon,tue,wed,thu,fri,sat",
        "2027-01-04",
    )
    fb_programmes.set_programme_line(db, ACTOR, code, "TBL-1", "table", 500, 1000)
    fb_programmes.set_programme_line(db, ACTOR, code, "NAP-1", "table", 1500, 0)
    fb_programmes.set_programme_line(db, ACTOR, code, "KIT-1", "kitchen", 800, 500)
    if activate:
        return fb_programmes.set_programme_status(db, ACTOR, code, "active")
    return fb_programmes.get_programme(db, code)


def make_second_programme(db: Database) -> Row:
    """PROG-2 at RST-02/north: 50 covers, 2 par days, Mon-Fri."""
    fb_programmes.add_programme(
        db,
        ACTOR,
        "PROG-2",
        "RST-02",
        "north",
        "North daily service",
        "cafe",
        50,
        2,
        "mon,tue,wed,thu,fri",
        "2027-01-04",
    )
    fb_programmes.set_programme_line(db, ACTOR, "PROG-2", "TBL-1", "table", 500, 0)
    fb_programmes.set_programme_line(db, ACTOR, "PROG-2", "NAP-1", "table", 1000, 0)
    return fb_programmes.set_programme_status(db, ACTOR, "PROG-2", "active")


def make_group(db: Database, fixed_fee_cents: int = 10000) -> Row:
    """GRP-1 billed to RST-01; shares 6000/4000 across both sites."""
    fb_groups.add_group(db, ACTOR, "GRP-1", "Bistro group", "RST-01", fixed_fee_cents)
    fb_groups.add_group_member(db, ACTOR, "GRP-1", "RST-01", "main", 6000, "2027-01-01")
    return fb_groups.add_group_member(db, ACTOR, "GRP-1", "RST-02", "north", 4000, "2027-01-01")


def make_chef(db: Database, code: str = "CHEF-1", sets: int = 5) -> Row:
    add_wearer(db, ACTOR, "W-ANA", "RST-01", "Ana", site_code="main", department="kitchen")
    return fb_chef.add_assignment(
        db,
        ACTOR,
        code,
        "RST-01",
        "main",
        "W-ANA",
        "JKT-1",
        "head_chef",
        "M",
        sets,
        7,
        "2027-01-04",
        personalisation="Ana - Head Chef",
        programme_code="PROG-1",
    )


def make_audit(db: Database, code: str = "HYG-1", threshold_bps: int = 8000) -> Row:
    """Scheduled audit, 100 points: storage 40 critical, handling 60."""
    fb_hygiene.add_audit(
        db,
        ACTOR,
        code,
        "RST-01",
        "main",
        "Inspector Ivy",
        "2027-02-01",
        threshold_bps,
        programme_code="PROG-1",
    )
    fb_hygiene.add_audit_item(db, ACTOR, code, "storage", "Clean linen separated", 40, True)
    return fb_hygiene.add_audit_item(db, ACTOR, code, "handling", "Soiled bags sealed", 60)
