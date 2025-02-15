"""Shared seeding for the portal tests, in one place.

Everything seeds through the real domain paths -- customer, sites,
items, contract with par lines, portal accounts, ordering rule,
approval policy, completed deliveries -- so the figures are the
ones production code produces:

* contract C-1 at site north, delivery mon/wed/fri; SHT-Q par 100
  at a contract rental of 150 cents, TWL-B par 200 at 60 cents;
* rule RULE-1: order mon-fri 06:00-18:00, cut-off 14:00, lead
  2 days, 10-500 pieces per order, 5-300 per line, pack 5;
* policy POL-1: approval above 10000 cents or 100 pieces, two
  levels from approver, escalation after 48 hours;
* February deliveries D-1 (Mon 2027-02-01, short 10 sheets,
  completed on time) and D-2 (Wed 2027-02-03, in full, completed
  a day late): planned 200, delivered 190, collected 80, shortage
  10, usage value 140x150 + 50x60 = 24000 cents, OTIF 0 of 2.

Completion dates are audit stamps the delivery domain writes from
the wall clock and offers no backdating for, so the seed restamps
the completion audit rows -- a delivery completed on a stated past
date is a state the domain cannot produce on demand in a test.
"""

from __future__ import annotations

from conftest import make_customer, make_item
from linenloop import portal_accounts, portal_delegations, portal_rules
from linenloop.billing import generate_invoice
from linenloop.contracts import add_contract, set_contract_line, set_contract_status
from linenloop.db import Database
from linenloop.deliveries import (
    add_delivery_line,
    complete_delivery,
    dispatch_delivery,
    pick_delivery,
    plan_delivery,
)
from linenloop.inventory import move_stock, receive_stock
from linenloop.invoice_lifecycle import issue_invoice
from linenloop.service_levels import (
    add_service_level,
    apply_service_credit,
    approve_service_credit,
    assess_service_credit,
)
from linenloop.sites import add_site

ACTOR = "sam"
REVIEWER = "rue"
FEBRUARY = ("2027-02-01", "2027-02-28")


def hotel(db: Database) -> None:
    """Customer, two sites, two items, active contract C-1 at north."""
    make_customer(db)
    add_site(db, ACTOR, "HTL-01", "north", "North Wing")
    add_site(db, ACTOR, "HTL-01", "south", "South Wing")
    make_item(db, rental_cents=185)
    make_item(db, code="TWL-B", name="Bath towel", category="towel", rental_cents=60)
    add_contract(db, ACTOR, "C-1", "HTL-01", "2027-01-01", site_code="north")
    set_contract_line(db, ACTOR, "C-1", "SHT-Q", 100, rental_cents=150)
    set_contract_line(db, ACTOR, "C-1", "TWL-B", 200)
    set_contract_status(db, ACTOR, "C-1", "active")


def account(db: Database, code: str, role: str, site: str = "", activate: bool = True) -> None:
    portal_accounts.add_account(
        db,
        ACTOR,
        code,
        "HTL-01",
        code.title(),
        f"{code.lower()}@harbour.example",
        role,
        site_code=site,
        on="2027-01-04",
    )
    if activate:
        portal_accounts.set_account_status(db, ACTOR, code, "active", on="2027-01-04")


def accounts(db: Database) -> None:
    account(db, "ORD-1", "orderer", site="north")
    account(db, "ORD-2", "orderer", site="south")
    account(db, "APP-1", "approver")
    account(db, "ADM-1", "admin")
    account(db, "VIEW-1", "viewer", site="north")


def rule(db: Database) -> None:
    portal_rules.add_rule(
        db,
        ACTOR,
        "RULE-1",
        "HTL-01",
        "mon,tue,wed,thu,fri",
        "06:00",
        "18:00",
        "14:00",
        2,
        10,
        500,
        5,
        300,
        "2027-01-01",
        pack_multiple=5,
    )


def policy(db: Database) -> None:
    portal_delegations.add_policy(
        db,
        ACTOR,
        "POL-1",
        "HTL-01",
        10000,
        100,
        "approver",
        "2027-01-01",
        levels=2,
        escalation_hours=48,
    )


def portal_world(db: Database) -> None:
    hotel(db)
    accounts(db)
    rule(db)
    policy(db)


def _delivery(
    db: Database,
    code: str,
    on: str,
    completed_on: str,
    lines: tuple[tuple[str, str, int], ...],
    delivered: dict[str, int],
    collected: dict[str, int],
) -> None:
    plan_delivery(db, ACTOR, code, "C-1", on)
    for item, kind, quantity in lines:
        add_delivery_line(db, ACTOR, code, item, kind, quantity)
    pick_delivery(db, ACTOR, code)
    dispatch_delivery(db, ACTOR, code)
    complete_delivery(db, ACTOR, code, delivered=delivered, collected=collected)
    with db.write():
        db.execute(
            "UPDATE audit_log SET created_at = ? WHERE entity = 'delivery'"
            " AND action = 'delivery.status'"
            ' AND detail LIKE \'%"to": "delivered"%\''
            " AND entity_id = (SELECT id FROM deliveries WHERE code = ?)",
            (f"{completed_on}T12:00:00+00:00", code),
        )


def february_deliveries(db: Database) -> None:
    receive_stock(db, ACTOR, "SHT-Q", 1000)
    receive_stock(db, ACTOR, "TWL-B", 1000)
    move_stock(db, ACTOR, "SHT-Q", "plant", "customer", 200, customer_code="HTL-01")
    _delivery(
        db,
        "D-1",
        "2027-02-01",
        "2027-02-01",
        (("SHT-Q", "deliver", 100), ("TWL-B", "deliver", 50), ("SHT-Q", "collect", 80)),
        {"SHT-Q": 90, "TWL-B": 50},
        {"SHT-Q": 80},
    )
    _delivery(
        db,
        "D-2",
        "2027-02-03",
        "2027-02-04",
        (("SHT-Q", "deliver", 50),),
        {"SHT-Q": 50},
        {},
    )


def sla_world(db: Database) -> None:
    """Portal world plus February deliveries, invoice and applied credit.

    The February invoice prices delivered pieces at contract rental:
    24000 cents. OTIF 0 against a 9500 bps target at 100 bps per
    point caps at 1000 bps, so the credit is exactly 2400 cents,
    approved by a second person and applied as a credit note.
    """
    portal_world(db)
    february_deliveries(db)
    generate_invoice(db, ACTOR, "INV-2027-02", "HTL-01", *FEBRUARY)
    issue_invoice(db, ACTOR, "INV-2027-02", "2027-03-01")
    add_service_level(db, ACTOR, "SL-1", customer_code="HTL-01", otif_target_bps=9500)
    assess_service_credit(db, ACTOR, "SC-1", "SL-1", *FEBRUARY)
    approve_service_credit(db, REVIEWER, "SC-1")
    apply_service_credit(db, ACTOR, "SC-1", "INV-2027-02", "CN-1")
