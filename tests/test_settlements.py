"""Gateway settlement import, exact matching, and exceptions."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from finance2_seed import ACTOR, card_payment, gateway, issued_invoice, manual_invoice
from linenloop import gateways, settlement_match
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError

HEADER = "settlement_ref,payment_ref,invoice_code,gross,fee,net,currency,settled_on"


def write_file(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def import_csv(db: Database, tmp_path: Path, rows: list[str], code: str = "SET-1") -> dict:
    path = write_file(tmp_path, f"{code}.csv", "\n".join([HEADER, *rows]) + "\n")
    return gateways.import_settlement_file(db, ACTOR, code, "GW-1", path.name, "csv", str(tmp_path))


def test_import_and_exact_match(db: Database, tmp_path: Path) -> None:
    issued_invoice(db)
    card_payment(db)  # 1850, reference gw-ref-1, paid 2027-02-10
    gateway(db)  # 290 bps: expected fee on 1850 is 54
    batch = import_csv(db, tmp_path, ["S-1,gw-ref-1,INV-1,18.50,0.54,17.96,USD,2027-02-12"])
    assert batch["status"] == "imported"
    assert (batch["rows_total"], batch["rows_ok"], batch["rows_failed"]) == (1, 1, 0)
    assert (batch["gross_cents"], batch["fee_cents"], batch["net_cents"]) == (
        1850,
        54,
        1796,
    )
    matched = settlement_match.match_settlement_batch(db, ACTOR, "SET-1")
    assert matched["status"] == "matched"
    assert matched["matched_now"] == 1
    assert matched["matched_net_cents"] == 1796
    assert matched["lines"][0]["customer_payment_code"] == "PAY-1"
    assert settlement_match.unmatched_payments(db, "2027-02-28") == []
    # Re-matching is a no-op, not a second settlement.
    again = settlement_match.match_settlement_batch(db, ACTOR, "SET-1")
    assert again["matched_now"] == 0
    assert again["status"] == "matched"


def test_unmatched_and_mismatched_lines_become_exceptions(db: Database, tmp_path: Path) -> None:
    issued_invoice(db)
    card_payment(db)
    manual_invoice(db, "INV-2", 1000)
    gateway(db)
    batch = import_csv(
        db,
        tmp_path,
        [
            "S-1,unknown-ref,INV-1,18.50,0.54,17.96,USD,2027-02-12",
            "S-2,gw-ref-1,INV-2,18.50,0.54,17.96,USD,2027-02-12",
            "S-3,gw-ref-1,INV-1,18.51,0.54,17.97,USD,2027-02-12",
        ],
    )
    assert batch["rows_ok"] == 3
    result = settlement_match.match_settlement_batch(db, ACTOR, "SET-1")
    assert result["matched_now"] == 0
    assert result["exceptioned_now"] == 3
    assert result["status"] == "partial"
    kinds = [row["kind"] for row in settlement_match.list_exceptions(db, "SET-1")]
    assert kinds == ["unknown_payment_ref", "invoice_not_allocated", "amount_mismatch"]
    summary = settlement_match.exception_summary(db, "SET-1")
    assert summary["open"] == 3
    assert summary["by_kind"]["amount_mismatch"]["open"] == 1
    # The payment is still unsettled, and says so.
    unsettled = settlement_match.unmatched_payments(db, "2027-02-28")
    assert [row["code"] for row in unsettled] == ["PAY-1"]


def test_fee_variance_and_currency_and_date_checks(db: Database, tmp_path: Path) -> None:
    issued_invoice(db)
    card_payment(db)
    gateway(db, fee_bps=290, tolerance=0)
    import_csv(
        db,
        tmp_path,
        [
            "S-1,gw-ref-1,INV-1,18.50,0.60,17.90,EUR,2027-02-09",
        ],
    )
    settlement_match.match_settlement_batch(db, ACTOR, "SET-1")
    kinds = {row["kind"] for row in settlement_match.list_exceptions(db, "SET-1")}
    assert kinds == {"unsupported_currency", "fee_variance", "settled_before_payment"}


def test_partial_import_records_bad_rows(db: Database, tmp_path: Path) -> None:
    issued_invoice(db)
    card_payment(db)
    gateway(db)
    batch = import_csv(
        db,
        tmp_path,
        [
            "S-1,gw-ref-1,INV-1,18.50,0.54,17.96,USD,2027-02-12",
            "S-2,gw-ref-1,INV-1,18.50,0.54,17.95,USD,2027-02-12",
            "S-1,gw-ref-1,INV-1,18.50,0.54,17.96,USD,2027-02-12",
            "S-4,gw-ref-1,INV-1,18.505,0.54,17.96,USD,2027-02-12",
        ],
    )
    assert batch["status"] == "partial"
    assert (batch["rows_ok"], batch["rows_failed"]) == (1, 3)
    exceptions = settlement_match.list_exceptions(db, "SET-1")
    assert [row["row_number"] for row in exceptions] == [2, 3, 4]
    assert "is not net" in exceptions[0]["detail"]
    assert "appears twice" in exceptions[1]["detail"]
    assert "fractional cents" in exceptions[2]["detail"]
    matched = settlement_match.match_settlement_batch(db, ACTOR, "SET-1")
    assert matched["matched_now"] == 1
    assert matched["status"] == "partial"  # failed rows keep it partial


def test_import_confinement_header_and_duplicate_file(db: Database, tmp_path: Path) -> None:
    gateway(db)
    outside = write_file(
        tmp_path, "outside.csv", HEADER + "\nS-1,r,,1.00,0.00,1.00,USD,2027-02-12\n"
    )
    base = tmp_path / "inbox"
    base.mkdir()
    with pytest.raises(ValidationError, match="escapes"):
        gateways.import_settlement_file(
            db, ACTOR, "SET-1", "GW-1", "../outside.csv", "csv", str(base)
        )
    bad = write_file(base, "bad.csv", "ref,amount\nS-1,1.00\n")
    with pytest.raises(ValidationError, match="header must be exactly"):
        gateways.import_settlement_file(db, ACTOR, "SET-1", "GW-1", bad.name, "csv", str(base))
    good = write_file(base, "good.csv", HEADER + "\nS-1,r,,1.00,0.00,1.00,USD,2027-02-12\n")
    gateways.import_settlement_file(db, ACTOR, "SET-1", "GW-1", good.name, "csv", str(base))
    with pytest.raises(ConflictError, match="already imported as SET-1"):
        gateways.import_settlement_file(db, ACTOR, "SET-2", "GW-1", good.name, "csv", str(base))
    assert outside.exists()


def test_json_import_refuses_float_money(db: Database, tmp_path: Path) -> None:
    issued_invoice(db)
    card_payment(db)
    gateway(db)
    rows = [
        {
            "settlement_ref": "S-1",
            "payment_ref": "gw-ref-1",
            "invoice_code": "INV-1",
            "gross": 18.50,
            "fee": "0.54",
            "net": "17.96",
            "currency": "USD",
            "settled_on": "2027-02-12",
        },
        {
            "settlement_ref": "S-2",
            "payment_ref": "gw-ref-1",
            "invoice_code": "INV-1",
            "gross": "18.50",
            "fee": "0.54",
            "net": "17.96",
            "currency": "USD",
            "settled_on": "2027-02-12",
            "surprise": "x",
        },
    ]
    path = write_file(tmp_path, "set.json", json.dumps(rows))
    batch = gateways.import_settlement_file(
        db, ACTOR, "SET-1", "GW-1", path.name, "json", str(tmp_path)
    )
    assert (batch["rows_ok"], batch["rows_failed"]) == (0, 2)
    details = [row["detail"] for row in settlement_match.list_exceptions(db, "SET-1")]
    assert "floats are not cents" in details[0]
    assert "unknown column" in details[1]


def test_ambiguous_reference_and_manual_match(db: Database, tmp_path: Path) -> None:
    issued_invoice(db)
    card_payment(db, "PAY-1", 1000, "shared-ref", "2027-02-10")
    # PAY-1 allocated 1000 of 1850; a second payment shares the ref.
    from linenloop import receivables

    receivables.record_customer_payment(
        db, ACTOR, "PAY-2", "HTL-01", 850, "card", "2027-02-11", "shared-ref"
    )
    gateway(db, fee_bps=0)
    import_csv(db, tmp_path, ["S-1,shared-ref,INV-1,8.50,0.00,8.50,USD,2027-02-12"])
    result = settlement_match.match_settlement_batch(db, ACTOR, "SET-1")
    assert result["matched_now"] == 0
    kinds = [row["kind"] for row in settlement_match.list_exceptions(db, "SET-1")]
    assert kinds == ["ambiguous_payment_ref"]
    # Manual choice still enforces exactness: PAY-1 is the wrong amount.
    with pytest.raises(ConflictError, match="manual match refused"):
        settlement_match.manual_match(db, ACTOR, "SET-1", "S-1", "PAY-1", "operator choice")
    matched = settlement_match.manual_match(
        db, ACTOR, "SET-1", "S-1", "PAY-2", "amount and date agree"
    )
    assert matched["lines"][0]["customer_payment_code"] == "PAY-2"
    assert matched["open_exceptions"] == 0
    with pytest.raises(StateError, match="matched"):
        settlement_match.manual_match(db, ACTOR, "SET-1", "S-1", "PAY-2", "again")


def test_duplicate_settlement_of_one_payment(db: Database, tmp_path: Path) -> None:
    issued_invoice(db)
    card_payment(db)
    gateway(db)
    import_csv(db, tmp_path, ["S-1,gw-ref-1,INV-1,18.50,0.54,17.96,USD,2027-02-12"])
    settlement_match.match_settlement_batch(db, ACTOR, "SET-1")
    import_csv(
        db,
        tmp_path,
        ["S-9,gw-ref-1,INV-1,18.50,0.54,17.96,USD,2027-02-13"],
        code="SET-2",
    )
    result = settlement_match.match_settlement_batch(db, ACTOR, "SET-2")
    assert result["matched_now"] == 0
    kinds = [row["kind"] for row in settlement_match.list_exceptions(db, "SET-2")]
    assert kinds == ["duplicate_settlement"]


def test_resolve_and_waive_exceptions(db: Database, tmp_path: Path) -> None:
    gateway(db)
    import_csv(db, tmp_path, ["S-1,ghost,,1.00,0.00,1.00,USD,2027-02-12"])
    settlement_match.match_settlement_batch(db, ACTOR, "SET-1")
    exception = settlement_match.list_exceptions(db, "SET-1")[0]
    waived = settlement_match.resolve_exception(
        db,
        ACTOR,
        int(exception["id"]),
        "waived",
        "test transaction, no payment expected",
    )
    assert waived["status"] == "waived"
    assert waived["resolved_by"] == ACTOR
    with pytest.raises(StateError, match="waived"):
        settlement_match.resolve_exception(db, ACTOR, int(exception["id"]), "resolved", "x")
    assert settlement_match.list_exceptions(db, "SET-1") == []
    assert len(settlement_match.list_exceptions(db, "SET-1", status="waived")) == 1
