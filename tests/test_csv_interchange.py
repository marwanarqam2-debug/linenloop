from __future__ import annotations

from pathlib import Path

import pytest

from conftest import seed_customer_item
from linenloop import csv_interchange as csvx
from linenloop.db import Database
from linenloop.errors import PartialError, ValidationError


def test_export_headers_and_money(db: Database) -> None:
    seed_customer_item(db)
    text = csvx.export_csv(db, "customers")
    lines = text.strip().splitlines()
    assert lines[0].startswith("code,name,kind,")
    assert "HTL-01" in lines[1]
    items = csvx.export_csv(db, "items")
    assert "1.85" in items and "24.00" in items
    with pytest.raises(ValidationError, match="unknown CSV entity"):
        csvx.export_csv(db, "widgets")


def test_parse_rejects_unknown_and_missing_columns() -> None:
    with pytest.raises(ValidationError, match="unknown column"):
        csvx.parse_csv_text("customers", "code,name,kind,surprise\nA,B,hotel,x\n")
    with pytest.raises(ValidationError, match="missing required"):
        csvx.parse_csv_text("customers", "code,name\nA,B\n")
    with pytest.raises(PartialError, match="row 2"):
        csvx.parse_csv_text("customers", "code,name,kind,credit_limit\nA,B,hotel,not-money\n")


def test_import_round_trip_and_partial(db: Database, tmp_path: Path) -> None:
    source = tmp_path / "customers.csv"
    source.write_text(
        "code,name,kind,credit_limit,payment_terms_days\n"
        "HTL-01,Harbour Hotel,hotel,1000.00,30\n"
        "SPA-01,City Spa,spa,500.00,14\n"
        "BAD-01,Broken,castle,1.00,30\n",
        encoding="utf-8",
    )
    dry = csvx.import_csv(db, "sam", "customers", source, dry_run=True)
    assert dry["created"] == ["HTL-01", "SPA-01"]
    assert len(dry["failures"]) == 1 and "row 4" in dry["failures"][0]
    assert db.query_one("SELECT COUNT(*) AS n FROM customers")["n"] == 0
    with pytest.raises(PartialError, match="partially applied"):
        csvx.import_csv(db, "sam", "customers", source)
    rows = db.query("SELECT code, credit_limit_cents FROM customers ORDER BY code")
    assert [row["code"] for row in rows] == ["HTL-01", "SPA-01"]
    assert rows[0]["credit_limit_cents"] == 100000
    exported = csvx.export_csv(db, "customers")
    assert "Harbour Hotel" in exported


def test_import_items_contracts_and_lines(db: Database, tmp_path: Path) -> None:
    seed_customer_item(db)
    contracts = tmp_path / "contracts.csv"
    contracts.write_text(
        "code,customer_code,starts_on,delivery_weekdays\nC-9,HTL-01,2027-01-01,mon,fri\n",
        encoding="utf-8",
    )
    # The weekday list contains commas, so it must be quoted in real files.
    contracts.write_text(
        'code,customer_code,starts_on,delivery_weekdays\nC-9,HTL-01,2027-01-01,"mon,fri"\n',
        encoding="utf-8",
    )
    assert csvx.import_csv(db, "sam", "contracts", contracts)["created"] == ["C-9"]
    lines = tmp_path / "lines.csv"
    lines.write_text(
        "contract_code,item_code,par_level,rental\nC-9,SHT-Q,40,1.50\n",
        encoding="utf-8",
    )
    assert csvx.import_csv(db, "sam", "contract_lines", lines)["created"] == ["C-9/SHT-Q"]
    with pytest.raises(ValidationError, match="export-only"):
        csvx.import_csv(db, "sam", "invoices", lines)


def test_import_sites_contacts_vehicles(db: Database, tmp_path: Path) -> None:
    seed_customer_item(db)
    sites = tmp_path / "sites.csv"
    sites.write_text(
        "customer_code,code,name,window_start,window_end\nHTL-01,north,North Wing,06:00,09:00\n",
        encoding="utf-8",
    )
    assert csvx.import_csv(db, "sam", "sites", sites)["created"] == ["north"]
    contacts = tmp_path / "contacts.csv"
    contacts.write_text(
        "customer_code,name,role,email,site_code,is_primary\n"
        "HTL-01,Jo,operations,jo@example.com,north,true\n",
        encoding="utf-8",
    )
    assert csvx.import_csv(db, "sam", "contacts", contacts)["created"] == ["HTL-01/Jo"]
    vehicles = tmp_path / "vehicles.csv"
    vehicles.write_text(
        "code,name,capacity_grams,capacity_pieces\nVAN-1,Sprinter,800000,2000\n",
        encoding="utf-8",
    )
    assert csvx.import_csv(db, "sam", "vehicles", vehicles)["created"] == ["VAN-1"]
    assert "North Wing" in csvx.export_csv(db, "sites")
    assert "jo@example.com" in csvx.export_csv(db, "contacts")
