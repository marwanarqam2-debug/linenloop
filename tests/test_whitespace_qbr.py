"""Whitespace gaps, matrix, opportunities and QBR packs."""

from __future__ import annotations

import json
from datetime import date

import pytest

from conftest import ACTOR, make_contract, make_customer, make_item, run_delivery
from linenloop import qbr, qbr_packs, whitespace
from linenloop.contracts import set_contract_line
from linenloop.db import Database
from linenloop.errors import ConflictError, ValidationError
from linenloop.success_common import parse_quarter, previous_quarter, quarter_of


@pytest.fixture()
def peers(db: Database) -> None:
    """HTL-01 rents sheets only; three peer hotels also rent towels."""
    make_item(db)  # SHT-Q sheet, 185 cents
    make_item(db, "TWL-B", "Bath towel", rental_cents=120, category="towel")
    make_item(db, "NAP-W", "Napkin", rental_cents=40, category="napkin")
    make_customer(db)
    make_contract(db, par_level=100)
    for index, par in enumerate((80, 100, 120), start=2):
        code = f"HTL-0{index}"
        make_customer(db, code, f"Hotel {index}")
        make_contract(db, code=f"C-{index}", customer_code=code, par_level=100)
        set_contract_line(db, ACTOR, f"C-{index}", "TWL-B", par)
    # Only one peer rents napkins: below the adoption threshold.
    set_contract_line(db, ACTOR, "C-2", "NAP-W", 200)


def test_quarter_parsing() -> None:
    assert parse_quarter("2027-Q1") == ("2027-Q1", date(2027, 1, 1), date(2027, 3, 31))
    assert parse_quarter("2027-q4")[2] == date(2027, 12, 31)
    assert previous_quarter("2027-Q1")[0] == "2026-Q4"
    assert quarter_of(date(2027, 5, 9))[0] == "2027-Q2"
    with pytest.raises(ValidationError, match="quarter must look"):
        parse_quarter("2027-Q5")
    with pytest.raises(ValidationError, match="quarter must look"):
        parse_quarter("Q1 2027")


def test_customer_gaps_cross_sell(db: Database, peers: None) -> None:
    result = whitespace.customer_gaps(db, "HTL-01")
    assert result["segment_basis"] == "kind:hotel"
    assert result["peers"] == 3
    gaps = result["gaps"]
    assert [gap["category"] for gap in gaps] == ["towel", "napkin"]
    gap = gaps[0]
    assert gap["kind"] == "cross_sell"
    assert gap["peer_adoption_bps"] == 10000
    assert gap["median_peer_par"] == 100
    assert gap["median_unit_cents"] == 120
    # Mon/Wed/Fri contract: 3 * 52 / 12 = 13 turns a month.
    assert gap["turns_per_month"] == 13.0
    assert gap["estimated_monthly_cents"] == 100 * 120 * 13
    assert gap["estimated_annual_cents"] == 100 * 120 * 13 * 12
    assert result["total_estimated_monthly_cents"] == sum(
        g["estimated_monthly_cents"] for g in gaps
    )


def test_expansion_gap_and_threshold(db: Database, peers: None) -> None:
    set_contract_line(db, ACTOR, "C-1", "TWL-B", 40)
    result = whitespace.customer_gaps(db, "HTL-01")
    gap = next(g for g in result["gaps"] if g["category"] == "towel")
    assert gap["kind"] == "expansion"
    assert gap["customer_par"] == 40
    assert gap["delta_par"] == 60
    # At 75% of median par the expansion disappears.
    set_contract_line(db, ACTOR, "C-1", "TWL-B", 75)
    assert [g["category"] for g in whitespace.customer_gaps(db, "HTL-01")["gaps"]] == ["napkin"]
    # Napkins: 1 of 3 peers = 3333 bps, visible only at a lower bar.
    set_contract_line(db, ACTOR, "C-1", "TWL-B", 100)
    low = whitespace.customer_gaps(db, "HTL-01", min_adoption_bps=3000)
    assert [gap["category"] for gap in low["gaps"]] == ["napkin"]
    assert whitespace.customer_gaps(db, "HTL-01", min_adoption_bps=5000)["gaps"] == []
    with pytest.raises(ValidationError, match="adoption"):
        whitespace.customer_gaps(db, "HTL-01", min_adoption_bps=10001)


def test_segment_fallback_says_so(db: Database) -> None:
    make_item(db)
    make_item(db, "TWL-B", "Bath towel", rental_cents=120, category="towel")
    make_customer(db, "SPA-01", "Spa", kind="spa")
    make_contract(db, code="C-S", customer_code="SPA-01", par_level=50)
    make_customer(db)
    make_contract(db, par_level=100)
    set_contract_line(db, ACTOR, "C-1", "TWL-B", 90)
    result = whitespace.customer_gaps(db, "SPA-01")
    assert result["segment_basis"] == "all_active_customers"
    assert result["peers"] == 1
    assert result["gaps"][0]["category"] == "towel"


def test_matrix_and_opportunities(db: Database, peers: None) -> None:
    matrix = whitespace.whitespace_matrix(db, kind="hotel")
    assert matrix[0]["customer_code"] == "HTL-01"
    cells = matrix[0]["cells"]
    assert cells["sheet"]["state"] == "held"
    assert cells["towel"]["state"] == "cross_sell"
    assert cells["napkin"]["state"] in ("cross_sell", "none")
    assert cells["uniform"]["state"] == "none"
    opportunities = whitespace.top_opportunities(db, kind="hotel", limit=5)
    assert opportunities[0]["customer_code"] == "HTL-01"
    assert opportunities[0]["category"] == "towel"
    assert all(
        opportunities[i]["estimated_monthly_cents"]
        >= opportunities[i + 1]["estimated_monthly_cents"]
        for i in range(len(opportunities) - 1)
    )
    with pytest.raises(ValidationError, match="customer kind"):
        whitespace.whitespace_matrix(db, kind="castle")


@pytest.fixture()
def traded(db: Database, peers: None) -> None:
    from linenloop.inventory import move_stock, receive_stock

    receive_stock(db, ACTOR, "SHT-Q", 600)
    move_stock(db, ACTOR, "SHT-Q", "plant", "customer", 100, customer_code="HTL-01")
    run_delivery(db, code="D-1", on="2027-02-01", lines=(("deliver", 100),))
    run_delivery(
        db, code="D-2", on="2027-02-03", lines=(("deliver", 100),), delivered={"SHT-Q": 50}
    )
    from linenloop.billing import generate_invoice
    from linenloop.invoice_lifecycle import issue_invoice

    generate_invoice(db, ACTOR, "INV-1", "HTL-01", "2027-01-01", "2027-03-31")
    issue_invoice(db, ACTOR, "INV-1", "2027-03-31")


def test_qbr_assembly(db: Database, traded: None) -> None:
    pack = qbr.assemble_qbr(db, "HTL-01", "2027-Q1")
    assert pack["quarter"] == "2027-Q1"
    assert pack["period_start"] == "2027-01-01"
    assert pack["period_end"] == "2027-03-31"
    assert pack["service"]["deliveries"] == 2
    assert pack["service"]["otif_bps"] == 5000
    assert pack["financial"]["invoiced_cents"] > 0
    assert pack["usage"]["pieces_delivered"] == 150
    assert pack["usage"]["pieces_by_category"][0]["category"] == "sheet"
    assert pack["prior_quarter"]["quarter"] == "2026-Q4"
    assert pack["comparison"]["otif_bps_delta"] is None  # no prior deliveries
    actions = " ".join(action["action"] for action in pack["actions"])
    assert "OTIF recovery" in actions
    assert "towel" in actions


def test_qbr_text_and_json_rendering(db: Database, traded: None) -> None:
    preview = qbr_packs.preview_qbr(db, "HTL-01", "2027-Q1", "text")
    content = str(preview["content"])
    assert content.startswith("Quarterly business review Harbour Hotel 2027-Q1\n===")
    assert "Customer: Harbour Hotel (HTL-01, hotel)" in content
    assert "OTIF: 50.0%" in content
    assert "Actions:" in content
    assert preview["stored"] is False
    assert len(str(preview["content_hash"])) == 64
    as_json = qbr_packs.preview_qbr(db, "HTL-01", "2027-Q1", "json")
    parsed = json.loads(str(as_json["content"]))
    assert parsed["kind"] == "qbr_pack"
    assert parsed["financial"]["net_revenue_cents"] > 0
    with pytest.raises(ValidationError, match="pack format"):
        qbr_packs.preview_qbr(db, "HTL-01", "2027-Q1", "pdf")


def test_qbr_pack_storage_and_duplicate_guard(db: Database, traded: None) -> None:
    row = qbr_packs.generate_qbr(db, ACTOR, "QBR-1", "HTL-01", "2027-Q1", "text")
    assert row["hash_valid"] is True
    assert row["summary"]["otif_bps"] == 5000
    assert row["summary"]["actions"] >= 2
    with pytest.raises(ConflictError, match="already has a text QBR pack"):
        qbr_packs.generate_qbr(db, ACTOR, "QBR-2", "HTL-01", "2027-Q1", "text")
    other = qbr_packs.generate_qbr(db, ACTOR, "QBR-3", "HTL-01", "2027-Q1", "json")
    assert other["format"] == "json"
    packs = qbr_packs.list_packs(db, customer_code="HTL-01")
    assert [pack["code"] for pack in packs] == ["QBR-3", "QBR-1"]
    assert qbr_packs.list_packs(db, quarter="2027-Q2") == []
    assert "content" not in packs[0]
