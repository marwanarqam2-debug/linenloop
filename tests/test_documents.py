"""Document generation: structure, rendering, escaping, stored hash."""

from __future__ import annotations

import json

import pytest

from conftest import ACTOR, run_delivery, seed_contract_stock
from linenloop import documents
from linenloop.billing import generate_invoice
from linenloop.customers import add_customer
from linenloop.db import Database
from linenloop.documents_html import render_html
from linenloop.errors import StateError
from linenloop.statements import generate_statement_run


@pytest.fixture()
def billed(db: Database) -> None:
    seed_contract_stock(db)
    run_delivery(
        db,
        lines=(("deliver", 100), ("collect", 90)),
        delivered={"SHT-Q": 95},
        collected={"SHT-Q": 88},
        damaged={"SHT-Q": 2},
    )
    generate_invoice(db, ACTOR, "INV-1", "HTL-01", "2027-02-01", "2027-02-28")


def test_invoice_document_structure_and_text(db: Database, billed: None) -> None:
    document = documents.invoice_document(db, "INV-1")
    assert document["kind"] == "invoice"
    assert document["totals"]["total_cents"] > 0
    assert document["lines"][0]["quantity"] == 95
    text = documents.render_text(document)
    assert "Invoice INV-1" in text
    assert "Harbour Hotel (HTL-01)" in text
    assert "Total:" in text
    parsed = json.loads(documents.render_json(document))
    assert parsed["meta"]["invoice_code"] == "INV-1"


def test_delivery_note_document(db: Database, billed: None) -> None:
    document = documents.delivery_note_document(db, "D-1")
    assert document["totals"] == {
        "delivered_pieces": 95,
        "collected_pieces": 88,
        "damaged_pieces": 2,
    }
    text = documents.render_text(document)
    assert "deliver SHT-Q: planned 100, actual 95" in text
    assert "damaged 2" in text


def test_statement_document(db: Database, billed: None) -> None:
    from linenloop.invoice_lifecycle import issue_invoice

    issue_invoice(db, ACTOR, "INV-1", "2027-02-15")
    generate_statement_run(db, ACTOR, "STMT-1", "2027-02-01", "2027-02-28")
    document = documents.statement_document(db, "STMT-1", "HTL-01")
    assert document["kind"] == "statement"
    assert "closing_cents" in document["totals"]
    with pytest.raises(StateError, match="customer"):
        documents.build_document(db, "statement", "STMT-1")


def test_html_escapes_customer_text(db: Database) -> None:
    add_customer(
        db,
        ACTOR,
        "EVIL-1",
        '<script>alert("x")</script> & Sons',
        "hotel",
        address='1 <b>Main</b> & "High" Street',
    )
    document = {
        "kind": "invoice",
        "title": "Invoice <INV-9>",
        "customer": {
            "code": "EVIL-1",
            "name": '<script>alert("x")</script> & Sons',
            "email": "",
            "address": '1 <b>Main</b> & "High" Street',
        },
        "meta": {"invoice_code": "INV-9"},
        "lines": [
            {
                "item_code": "SHT-Q",
                "description": "Sheet <queen>",
                "quantity": 1,
                "unit_cents": 185,
                "amount_cents": 185,
            }
        ],
        "totals": {"total_cents": 185},
    }
    page = render_html(document)
    assert "<script>" not in page
    assert "&lt;script&gt;" in page
    assert "&amp; Sons" in page
    assert "Sheet &lt;queen&gt;" in page
    assert "1.85" in page


def test_generate_and_store_document(db: Database, billed: None) -> None:
    stored = documents.generate_document(db, ACTOR, "DOC-1", "invoice", "INV-1", format="html")
    assert stored["hash_valid"] is True
    assert stored["format"] == "html"
    assert "<h1>Invoice INV-1</h1>" in str(stored["content"])
    listed = documents.list_documents(db, customer_code="HTL-01")
    assert [row["code"] for row in listed] == ["DOC-1"]
    assert "content" not in listed[0]
    # Tampering with stored content breaks the hash check.
    db.execute("UPDATE generated_documents SET content = 'forged' WHERE code = 'DOC-1'")
    assert documents.get_document(db, "DOC-1")["hash_valid"] is False
