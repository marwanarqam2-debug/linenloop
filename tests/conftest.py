"""Shared fixtures and factories.

Tests seed through domain functions, never raw inserts, unless the state
is one the domain refuses to create (those call sites say why). Factories
here keep that seeding in one place so a signature change touches one
file instead of every test module.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from linenloop.cli import main
from linenloop.contracts import add_contract, set_contract_line, set_contract_status
from linenloop.customers import add_customer
from linenloop.db import Database, Row
from linenloop.items import add_item
from linenloop.sites import add_site

ACTOR = "sam"


def table_names(db: Database) -> set[str]:
    """All table names in the test database (for health-check calls)."""
    return {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }


@pytest.fixture()
def db() -> Iterator[Database]:
    database = Database(":memory:")
    database.migrate()
    yield database
    database.close()


@pytest.fixture()
def file_db(tmp_path: Path) -> Iterator[Database]:
    """A file-backed database with one customer and item seeded."""
    database = Database(tmp_path / "plant.db")
    database.migrate()
    make_customer(database)
    make_item(database)
    yield database
    database.close()


class Cli:
    """Run the real CLI against a throwaway database file."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def __call__(self, *argv: str, actor: str | None = ACTOR) -> int:
        args = ["--db", str(self.path)]
        if actor:
            args += ["--actor", actor]
        return main([*args, *argv])

    def ok(self, *argv: str, actor: str | None = ACTOR) -> None:
        """Run a command that must succeed; failure shows the argv."""
        status = self(*argv, actor=actor)
        assert status == 0, f"{argv} exited {status}"

    def add_customer(
        self, code: str = "HTL-01", name: str = "Harbour", credit_limit: str | None = None
    ) -> None:
        argv = ["customer", "add", "--code", code, "--name", name, "--kind", "hotel"]
        if credit_limit:
            argv += ["--credit-limit", credit_limit]
        self.ok(*argv)

    def add_contract(
        self,
        code: str = "C-1",
        customer: str = "HTL-01",
        starts: str = "2027-01-01",
        weekdays: str = "mon,wed,fri",
        *extra: str,
    ) -> None:
        self.ok(
            "contract",
            "add",
            "--code",
            code,
            "--customer",
            customer,
            "--starts",
            starts,
            "--weekdays",
            weekdays,
            *extra,
        )

    def add_staff(
        self, code: str = "WSH-1", name: str = "Wren", role: str = "washer_operator", *extra: str
    ) -> None:
        self.ok("staff", "add", "--code", code, "--name", name, "--role", role, *extra)

    def add_site(
        self,
        customer: str = "HTL-01",
        code: str = "north",
        name: str = "North Wing",
        latitude: str = "51.51",
    ) -> None:
        self.ok(
            "site",
            "add",
            "--customer",
            customer,
            "--code",
            code,
            "--name",
            name,
            "--window-start",
            "06:00",
            "--window-end",
            "09:00",
            "--latitude",
            latitude,
            "--longitude",
            "-0.12",
        )

    def add_contact(self, customer: str = "HTL-01", *extra: str) -> None:
        self.ok(
            "contact",
            "add",
            "--customer",
            customer,
            "--name",
            "Jo",
            "--role",
            "operations",
            "--email",
            "jo@example.com",
            *extra,
        )

    def add_machine(
        self,
        code: str = "W-1",
        plant: str = "NORTH",
        name: str = "Washer 1",
        programs: str = "standard,whites_hot",
    ) -> None:
        self.ok(
            "machine",
            "add",
            "--code",
            code,
            "--plant",
            plant,
            "--name",
            name,
            "--kind",
            "washer",
            "--capacity-grams",
            "120000",
            "--programs",
            programs,
        )

    def generate_invoice(
        self,
        code: str = "INV-1",
        customer: str = "HTL-01",
        start: str = "2027-02-01",
        end: str = "2027-02-28",
    ) -> None:
        self.ok(
            "invoice",
            "generate",
            "--code",
            code,
            "--customer",
            customer,
            "--period-start",
            start,
            "--period-end",
            end,
        )

    def add_vehicle(self, code: str = "VAN-1", name: str = "Sprinter") -> None:
        self.ok(
            "vehicle",
            "add",
            "--code",
            code,
            "--name",
            name,
            "--capacity-grams",
            "800000",
            "--capacity-pieces",
            "2000",
        )

    def move_stock(
        self, item: str, source: str, target: str, quantity: int, plant: str | None = None
    ) -> None:
        argv = [
            "stock",
            "move",
            "--item",
            item,
            "--from",
            source,
            "--to",
            target,
            "--quantity",
            str(quantity),
        ]
        if plant:
            argv += ["--plant", plant]
        self.ok(*argv)

    def add_item(
        self, code: str = "SHT-Q", name: str = "Sheet", weight_grams: int | None = None
    ) -> None:
        argv = [
            "item",
            "add",
            "--code",
            code,
            "--name",
            name,
            "--category",
            "sheet",
            "--rental",
            "1.85",
            "--replacement",
            "24.00",
        ]
        if weight_grams:
            argv += ["--weight-grams", str(weight_grams)]
        self.ok(*argv)


@pytest.fixture()
def cli(tmp_path: Path) -> Cli:
    return Cli(tmp_path / "plant.db")


def make_customer(
    db: Database, code: str = "HTL-01", name: str = "Harbour Hotel", **kwargs: Any
) -> Row:
    return add_customer(db, ACTOR, code, name, kwargs.pop("kind", "hotel"), **kwargs)


def make_customer_site(
    db: Database,
    code: str = "HTL-01",
    name: str = "Harbour Hotel",
    kind: str = "hotel",
    site: str = "north",
    site_name: str = "North Wing",
) -> None:
    """A customer with one site: the seed shape every vertical starts from."""
    make_customer(db, code=code, name=name, kind=kind)
    add_site(db, ACTOR, code, site, site_name)


def make_item(
    db: Database,
    code: str = "SHT-Q",
    name: str = "Queen sheet",
    rental_cents: int = 185,
    replacement_cents: int = 2400,
    **kwargs: Any,
) -> Row:
    return add_item(
        db,
        ACTOR,
        code,
        name,
        kwargs.pop("category", "sheet"),
        rental_cents,
        replacement_cents,
        **kwargs,
    )


def make_contract(
    db: Database,
    code: str = "C-1",
    customer_code: str = "HTL-01",
    item_code: str | None = "SHT-Q",
    par_level: int = 100,
    activate: bool = True,
    **kwargs: Any,
) -> Row:
    contract = add_contract(db, ACTOR, code, customer_code, "2027-01-01", **kwargs)
    if item_code is not None:
        set_contract_line(db, ACTOR, code, item_code, par_level)
        if activate:
            contract = set_contract_status(db, ACTOR, code, "active")
    return contract


def seed_customer_item(db: Database, stock: int = 0, **item_kwargs: Any) -> None:
    """The HTL-01 / SHT-Q pair most domain tests start from."""
    make_customer(db)
    make_item(db, **item_kwargs)
    if stock:
        from linenloop.inventory import receive_stock

        receive_stock(db, ACTOR, "SHT-Q", stock)


def seed_contract_stock(
    db: Database, stock: int = 200, on_site: int = 100, **customer_kwargs: Any
) -> None:
    """Customer, item, active C-1 contract at par 100, stock split plant/site."""
    from linenloop.inventory import move_stock, receive_stock

    make_customer(db, **customer_kwargs)
    make_item(db, weight_grams=650)
    make_contract(db)
    receive_stock(db, ACTOR, "SHT-Q", stock)
    if on_site:
        move_stock(db, ACTOR, "SHT-Q", "plant", "customer", on_site, customer_code="HTL-01")


def run_delivery(
    db: Database,
    code: str = "D-1",
    on: str = "2027-02-01",
    lines: tuple[tuple[str, int], ...] = (("collect", 100),),
    **actuals: dict[str, int],
) -> None:
    """Plan, pick, dispatch and complete one delivery on contract C-1."""
    from linenloop.deliveries import (
        add_delivery_line,
        complete_delivery,
        dispatch_delivery,
        pick_delivery,
        plan_delivery,
    )

    plan_delivery(db, ACTOR, code, "C-1", on)
    for kind, quantity in lines:
        add_delivery_line(db, ACTOR, code, "SHT-Q", kind, quantity)
    pick_delivery(db, ACTOR, code)
    dispatch_delivery(db, ACTOR, code)
    complete_delivery(db, ACTOR, code, **actuals)


def make_site_delivery(
    db: Database,
    code: str,
    customer: str,
    site: str,
    on: str,
    quantity: int = 10,
    line_quantity: int = 100,
) -> None:
    """One planned delivery on its own active site contract at NORTH."""
    from linenloop.deliveries import add_delivery_line, plan_delivery

    contract = f"C-{code}"
    add_contract(db, ACTOR, contract, customer, "2027-01-01", site_code=site, plant_code="NORTH")
    set_contract_line(db, ACTOR, contract, "SHT-Q", line_quantity)
    set_contract_status(db, ACTOR, contract, "active")
    plan_delivery(db, ACTOR, code, contract, on)
    add_delivery_line(db, ACTOR, code, "SHT-Q", "deliver", quantity)


def make_plant(db: Database, code: str = "NORTH", name: str = "North plant", **kwargs: Any) -> Row:
    from linenloop.plants import add_plant

    return add_plant(db, ACTOR, code, name, **kwargs)


def make_meter_with_readings(
    db: Database, readings: list[tuple[str, int]], code: str = "E-1"
) -> None:
    """Seed NORTH plant + an energy meter with cumulative readings."""
    from linenloop.telemetry import add_meter, record_reading

    make_plant(db)
    add_meter(db, ACTOR, code, "energy", plant_code="NORTH")
    for at, cumulative in readings:
        record_reading(db, ACTOR, code, at, cumulative)


def make_machine(db: Database, code: str = "W-1", plant_code: str = "NORTH", **kwargs: Any) -> Row:
    from linenloop.machines import add_machine

    kwargs.setdefault("name", "Washer 1")
    kwargs.setdefault("kind", "washer")
    kwargs.setdefault("capacity_grams", 120000)
    return add_machine(db, ACTOR, code, plant_code, **kwargs)


def make_chemco(db: Database, *, with_item: bool = False) -> None:
    """CHEMCO supplier listing an alkali drum (and optionally a sheet bale)."""
    from linenloop import consumables, suppliers

    consumables.add_consumable(db, ACTOR, "DET-ALK", "Alkali", "chemical", unit="ml")
    suppliers.add_supplier(db, ACTOR, "CHEMCO", "Chem Co", payment_terms_days=30)
    suppliers.add_supplier_product(
        db,
        ACTOR,
        "CHEMCO",
        "ALK-25L",
        "Drum",
        5000,
        unit="drum",
        consumable_code="DET-ALK",
        pack_quantity=25000,
    )
    if with_item:
        suppliers.add_supplier_product(
            db,
            ACTOR,
            "CHEMCO",
            "SHT-BALE",
            "Sheet bale",
            24000,
            unit="bale",
            item_code="SHT-Q",
            pack_quantity=50,
        )


def sent_chemco_order(db: Database, quantity: int = 4) -> None:
    """An approved, sent PO-1 for alkali drums at the NORTH plant."""
    from linenloop import purchase_orders

    purchase_orders.create_purchase_order(db, ACTOR, "PO-1", "CHEMCO", plant_code="NORTH")
    purchase_orders.add_po_line(db, ACTOR, "PO-1", "ALK-25L", quantity)
    purchase_orders.approve_purchase_order(db, "pat", "PO-1")
    purchase_orders.send_purchase_order(db, ACTOR, "PO-1", ordered_on="2027-01-04")


def chemco_receipt(db: Database, on: str = "2027-01-07", reason: str = "leaking") -> None:
    """GR-1 against PO-1: three alkali drums accepted, one rejected."""
    from linenloop import receipts

    receipts.record_receipt(
        db,
        ACTOR,
        "GR-1",
        "PO-1",
        {"ALK-25L": 3},
        on,
        rejected={"ALK-25L": 1},
        rejection_reason=reason,
    )


def received_chemco_order(db: Database) -> None:
    """Plant, Chemco, sent PO-1, and a 3-of-4 receipt with one rejection."""

    make_plant(db)
    make_chemco(db)
    sent_chemco_order(db, quantity=4)
    chemco_receipt(db)


def seed_piece_fleet(db: Database, count: int = 4, sites: tuple[str, ...] = ("north",)) -> None:
    """Customer HTL-01, item SHT-Q, plant NORTH, sites, tagged pieces."""
    from linenloop import pieces
    from linenloop.sites import add_site

    seed_customer_item(db)
    make_plant(db)
    for site in sites:
        add_site(db, ACTOR, "HTL-01", site, site.title())
    pieces.register_piece_range(db, ACTOR, "SHT-Q", "SHT", 1, count, plant_code="NORTH")


def move_piece(db: Database, tag: str, event: str, **kwargs: Any) -> Row:
    from linenloop import piece_lifecycle

    return piece_lifecycle.move_piece(db, ACTOR, tag, event, **kwargs)


def seed_chart_of_accounts(db: Database) -> None:
    """Accounts for every GL role plus a NORTH cost centre."""
    from linenloop import gl

    make_plant(db)
    chart = [
        ("1000", "Cash", "asset", "cash"),
        ("1100", "Accounts receivable", "asset", "accounts_receivable"),
        ("1200", "Input tax", "asset", "input_tax"),
        ("1500", "Fixed assets", "asset", "fixed_assets"),
        ("1590", "Accumulated depreciation", "asset", "accumulated_depreciation"),
        ("2000", "Accounts payable", "liability", "accounts_payable"),
        ("2100", "Tax payable", "liability", "tax_payable"),
        ("2200", "Deposits held", "liability", "deposits_held"),
        ("4000", "Rental revenue", "revenue", "revenue"),
        ("4100", "Sales returns", "revenue", "sales_returns"),
        ("4200", "Asset disposal", "revenue", "asset_disposal"),
        ("5000", "Purchases", "expense", "purchases"),
        ("5100", "Depreciation", "expense", "depreciation_expense"),
    ]
    for code, name, kind, role in chart:
        gl.add_account(db, ACTOR, code, name, kind)
        if role:
            gl.set_mapping(db, ACTOR, role, code)
    gl.add_cost_centre(db, ACTOR, "CC-NORTH", "North plant operations", "NORTH")


def approved_chemco_invoice(
    db: Database, issued_on: str = "2027-01-09", tax_cents: int = 0
) -> None:
    """CHEMCO order received, invoiced, matched and approved (SINV-1)."""
    from linenloop import receipts, supplier_invoices

    make_chemco(db)
    sent_chemco_order(db)
    receipts.record_receipt(db, ACTOR, "GR-1", "PO-1", {"ALK-25L": 4}, "2027-01-08")
    supplier_invoices.record_supplier_invoice(
        db,
        ACTOR,
        "SINV-1",
        "CHEMCO",
        "INV-900",
        issued_on,
        {"ALK-25L": (4, 5000)},
        purchase_order_code="PO-1",
        tax_cents=tax_cents,
    )
    supplier_invoices.match_supplier_invoice(db, ACTOR, "SINV-1")
    supplier_invoices.approve_supplier_invoice(db, "pat", "SINV-1")


def make_consumable(db: Database, code: str, name: str, category: str, unit: str = "piece") -> None:
    from linenloop import consumables

    consumables.add_consumable(db, ACTOR, code, name, category, unit=unit)


def make_supplier_offer(
    db: Database,
    supplier_code: str,
    supplier_name: str,
    sku: str,
    product_name: str,
    price_cents: int,
    consumable_code: str,
    *,
    lead_time_days: int | None = None,
    payment_terms_days: int | None = None,
    pack_quantity: int | None = None,
) -> None:
    """A supplier listing one consumable product."""
    from linenloop import suppliers

    suppliers.add_supplier(
        db,
        ACTOR,
        supplier_code,
        supplier_name,
        lead_time_days=lead_time_days or 7,
        payment_terms_days=payment_terms_days or 30,
    )
    suppliers.add_supplier_product(
        db,
        ACTOR,
        supplier_code,
        sku,
        product_name,
        price_cents,
        consumable_code=consumable_code,
        pack_quantity=pack_quantity or 1,
    )


def chemco_matched_invoice(db: Database, quantity: int = 4, tax_cents: int = 1000) -> None:
    """PO-1 for drums at 5000c, fully received, invoiced and matched."""
    from linenloop import receipts, supplier_invoices

    sent_chemco_order(db, quantity=quantity)
    receipts.record_receipt(db, ACTOR, "GR-1", "PO-1", {"ALK-25L": quantity}, "2027-01-08")
    supplier_invoices.record_supplier_invoice(
        db,
        ACTOR,
        "SINV-1",
        "CHEMCO",
        "INV-900",
        "2027-01-09",
        {"ALK-25L": (quantity, 5000)},
        purchase_order_code="PO-1",
        tax_cents=tax_cents,
    )
    supplier_invoices.match_supplier_invoice(db, ACTOR, "SINV-1")
