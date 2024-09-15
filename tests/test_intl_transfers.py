"""Cross-border transfers and customs declarations: states and gates."""

from __future__ import annotations

import sys

import pytest

from intl_seed import (
    ACTOR,
    DECLARED_CENTS,
    DUTY_CENTS,
    REVIEWER,
    declared_transfer,
    draft_transfer,
    filed_declaration,
    received_transfer,
    registry,
    tariffs,
)
from linenloop import intl_declarations, intl_transfer_flow, intl_transfers
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_transfer_lifecycle_exact_totals(db: Database) -> None:
    registry(db)
    tariffs(db)
    transfer = received_transfer(db)
    assert transfer["status"] == "received"
    assert transfer["pieces"] == 140
    assert transfer["declared_cents"] == DECLARED_CENTS
    assert transfer["duty_cents"] == DUTY_CENTS
    assert transfer["weight_grams"] == 120000
    assert transfer["received_on"] == "2027-02-09"
    lines = {line["commodity_code"]: line for line in transfer["lines"]}
    sheet = lines["6302.21"]
    assert sheet["declared_cents"] == 125000
    assert sheet["duty_cents"] == 18000
    assert sheet["rate_bps"] == 1200
    assert sheet["specific_cents_per_unit"] == 30
    assert sheet["tariff_code"] == "T-UK-EG-SHEET"
    towel = lines["6302.60"]
    assert towel["duty_cents"] == 1000  # minimum binds over 800 ad-valorem
    moves = [(e["from_status"], e["to_status"]) for e in transfer["events"]]
    assert moves == [
        ("draft", "declared"),
        ("declared", "in_transit"),
        ("in_transit", "cleared"),
        ("cleared", "received"),
    ]


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_transfer_requires_assignments_and_border(db: Database) -> None:
    registry(db)
    tariffs(db)
    # Same country is domestic movement, not a customs event.
    with pytest.raises(ValidationError, match="domestic"):
        intl_transfers.create_transfer(
            db,
            ACTOR,
            "TR-X",
            "NORTH",
            "DELTA",
            "UK",
            "UK",
            "2027-02-01",
            "2027-02-10",
        )
    # DELTA holds no UK assignment on the ship date.
    with pytest.raises(StateError, match="holds no assignment in UK"):
        intl_transfers.create_transfer(
            db,
            ACTOR,
            "TR-Y",
            "DELTA",
            "NORTH",
            "UK",
            "EG",
            "2027-02-01",
            "2027-02-10",
        )
    # Shipping before the assignments begin is equally unassigned.
    with pytest.raises(StateError, match="holds no assignment"):
        intl_transfers.create_transfer(
            db,
            ACTOR,
            "TR-Z",
            "NORTH",
            "DELTA",
            "UK",
            "EG",
            "2026-12-01",
            "2026-12-10",
        )
    with pytest.raises(ValidationError, match="expected date"):
        intl_transfers.create_transfer(
            db,
            ACTOR,
            "TR-W",
            "NORTH",
            "DELTA",
            "UK",
            "EG",
            "2027-02-10",
            "2027-02-01",
        )


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_transfer_lines_freeze_and_duplicates(db: Database) -> None:
    registry(db)
    tariffs(db)
    draft_transfer(db)
    with pytest.raises(ConflictError, match="already has a line"):
        intl_transfers.add_transfer_line(db, ACTOR, "TR-1", "SHT-Q", "6302.21", 5, 1250)
    with pytest.raises(ValidationError, match="integer cents"):
        intl_transfers.add_transfer_line(
            db,
            ACTOR,
            "TR-1",
            "TWL-B",
            "6302.21",
            5,
            4.0,  # type: ignore[arg-type]
        )
    intl_transfer_flow.declare_transfer(db, ACTOR, "TR-1", "2027-01-28")
    with pytest.raises(StateError, match="lines freeze"):
        intl_transfers.add_transfer_line(db, ACTOR, "TR-1", "TWL-B", "6302.21", 5, 400)


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_declare_without_tariff_refuses_whole_transfer(db: Database) -> None:
    registry(db)
    # Commodity exists but no lane pricing: declaring must not
    # silently price the line duty-free.
    from linenloop import intl_tariffs

    intl_tariffs.add_commodity(db, ACTOR, "6302.21", "Bed linen", "piece")
    intl_tariffs.add_commodity(db, ACTOR, "6302.60", "Towels", "piece")
    draft_transfer(db)
    with pytest.raises(ConflictError, match="no tariff in force"):
        intl_transfer_flow.declare_transfer(db, ACTOR, "TR-1", "2027-01-28")
    assert intl_transfers.get_transfer(db, "TR-1")["status"] == "draft"


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_declare_empty_and_late(db: Database) -> None:
    registry(db)
    tariffs(db)
    intl_transfers.create_transfer(
        db,
        ACTOR,
        "TR-EMPTY",
        "NORTH",
        "DELTA",
        "UK",
        "EG",
        "2027-02-01",
        "2027-02-10",
    )
    with pytest.raises(StateError, match="no lines"):
        intl_transfer_flow.declare_transfer(db, ACTOR, "TR-EMPTY", "2027-01-28")
    draft_transfer(db)
    with pytest.raises(StateError, match="cannot be declared after shipping"):
        intl_transfer_flow.declare_transfer(db, ACTOR, "TR-1", "2027-02-02")


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_dispatch_and_clearance_gates(db: Database) -> None:
    registry(db)
    tariffs(db)
    declared_transfer(db)
    # No declaration at all: dispatch refused.
    with pytest.raises(StateError, match="without a filed customs declaration"):
        intl_transfer_flow.advance_transfer(db, ACTOR, "TR-1", "in_transit", "2027-02-01")
    intl_declarations.create_declaration(db, ACTOR, "DEC-1", "TR-1")
    # A draft declaration is not a filed one.
    with pytest.raises(StateError, match="without a filed customs declaration"):
        intl_transfer_flow.advance_transfer(db, ACTOR, "TR-1", "in_transit", "2027-02-01")
    intl_declarations.decide_declaration(
        db, ACTOR, "DEC-1", "filed", "2027-01-29", broker_ref="BRK-9"
    )
    intl_transfer_flow.advance_transfer(db, ACTOR, "TR-1", "in_transit", "2027-02-01")
    # Filed but not accepted: clearance refused.
    with pytest.raises(StateError, match="cannot clear customs"):
        intl_transfer_flow.advance_transfer(db, ACTOR, "TR-1", "cleared", "2027-02-03")
    intl_declarations.decide_declaration(
        db, REVIEWER, "DEC-1", "held", "2027-02-03", note="inspection ordered"
    )
    intl_transfer_flow.advance_transfer(db, ACTOR, "TR-1", "customs_hold", "2027-02-03")
    with pytest.raises(StateError, match="cannot clear customs"):
        intl_transfer_flow.advance_transfer(db, ACTOR, "TR-1", "cleared", "2027-02-04")
    intl_declarations.decide_declaration(db, REVIEWER, "DEC-1", "released", "2027-02-04")
    cleared = intl_transfer_flow.advance_transfer(db, ACTOR, "TR-1", "cleared", "2027-02-05")
    assert cleared["status"] == "cleared"


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_illegal_transitions_and_cancellation(db: Database) -> None:
    registry(db)
    tariffs(db)
    draft_transfer(db)
    with pytest.raises(StateError, match="cannot move from draft to received"):
        intl_transfer_flow.advance_transfer(db, ACTOR, "TR-1", "received", "2027-02-09")
    with pytest.raises(StateError, match="use declare"):
        intl_transfer_flow.advance_transfer(db, ACTOR, "TR-1", "declared", "2027-01-28")
    with pytest.raises(ValidationError, match="needs a reason"):
        intl_transfer_flow.advance_transfer(db, ACTOR, "TR-1", "cancelled", "2027-01-20")
    cancelled = intl_transfer_flow.advance_transfer(
        db, ACTOR, "TR-1", "cancelled", "2027-01-20", note="order withdrawn"
    )
    assert cancelled["status"] == "cancelled"
    assert cancelled["cancel_reason"] == "order withdrawn"
    with pytest.raises(StateError, match="cannot move from cancelled"):
        intl_transfer_flow.advance_transfer(db, ACTOR, "TR-1", "in_transit", "2027-02-01")


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_declaration_snapshot_and_live_uniqueness(db: Database) -> None:
    registry(db)
    tariffs(db)
    declared_transfer(db)
    declaration = intl_declarations.create_declaration(db, ACTOR, "DEC-1", "TR-1")
    assert declaration["declared_cents"] == DECLARED_CENTS
    assert declaration["duty_cents"] == DUTY_CENTS
    assert declaration["lines_count"] == 2
    assert declaration["matches_transfer"] is True
    with pytest.raises(ConflictError, match="already has live declaration"):
        intl_declarations.create_declaration(db, ACTOR, "DEC-2", "TR-1")


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_declaration_before_pricing_refused(db: Database) -> None:
    registry(db)
    tariffs(db)
    draft_transfer(db)
    with pytest.raises(StateError, match="declare and price it"):
        intl_declarations.create_declaration(db, ACTOR, "DEC-1", "TR-1")


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_declaration_filing_rules(db: Database) -> None:
    registry(db)
    tariffs(db)
    declared_transfer(db)
    intl_declarations.create_declaration(db, ACTOR, "DEC-1", "TR-1")
    with pytest.raises(ValidationError, match="broker reference"):
        intl_declarations.decide_declaration(db, ACTOR, "DEC-1", "filed", "2027-01-29")
    with pytest.raises(StateError, match=r"after.*ships"):
        intl_declarations.decide_declaration(
            db, ACTOR, "DEC-1", "filed", "2027-02-02", broker_ref="BRK-9"
        )
    filed = intl_declarations.decide_declaration(
        db, ACTOR, "DEC-1", "filed", "2027-01-29", broker_ref="BRK-9"
    )
    assert filed["filed_by"] == ACTOR
    assert filed["broker_ref"] == "BRK-9"


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_declaration_segregation_and_reasons(db: Database) -> None:
    registry(db)
    tariffs(db)
    declared_transfer(db)
    filed_declaration(db)
    # The filer cannot accept their own declaration.
    with pytest.raises(StateError, match="different actor"):
        intl_declarations.decide_declaration(db, ACTOR, "DEC-1", "accepted", "2027-01-30")
    with pytest.raises(ValidationError, match="needs a reason"):
        intl_declarations.decide_declaration(db, REVIEWER, "DEC-1", "held", "2027-01-30")
    held = intl_declarations.decide_declaration(
        db, REVIEWER, "DEC-1", "held", "2027-01-30", note="valuation query"
    )
    assert held["status"] == "held"
    assert held["decision_note"] == "valuation query"
    # Release is segregated too.
    with pytest.raises(StateError, match="different actor"):
        intl_declarations.decide_declaration(db, ACTOR, "DEC-1", "released", "2027-01-31")
    released = intl_declarations.decide_declaration(db, REVIEWER, "DEC-1", "released", "2027-01-31")
    assert released["status"] == "released"
    moves = [(e["from_status"], e["to_status"]) for e in released["events"]]
    assert moves == [("draft", "filed"), ("filed", "held"), ("held", "released")]


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_rejected_declaration_can_be_replaced(db: Database) -> None:
    registry(db)
    tariffs(db)
    declared_transfer(db)
    filed_declaration(db)
    intl_declarations.decide_declaration(
        db, REVIEWER, "DEC-1", "rejected", "2027-01-30", note="wrong commodity code"
    )
    replacement = intl_declarations.create_declaration(db, ACTOR, "DEC-2", "TR-1")
    assert replacement["status"] == "draft"
    listed = intl_declarations.list_declarations(db, status="rejected")
    assert [d["code"] for d in listed] == ["DEC-1"]


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_transfer_list_filters(db: Database) -> None:
    registry(db)
    tariffs(db)
    received_transfer(db)
    draft_transfer(db, "TR-2")
    assert [t["code"] for t in intl_transfers.list_transfers(db, status="received")] == ["TR-1"]
    assert [t["code"] for t in intl_transfers.list_transfers(db, dest_country="EG")] == [
        "TR-1",
        "TR-2",
    ]
    with pytest.raises(ValidationError, match="status must be one of"):
        intl_transfers.list_transfers(db, status="lost")


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_transfer_rejected_at_customs(db: Database) -> None:
    registry(db)
    tariffs(db)
    declared_transfer(db)
    filed_declaration(db)
    intl_declarations.decide_declaration(db, REVIEWER, "DEC-1", "accepted", "2027-01-30")
    intl_transfer_flow.advance_transfer(db, ACTOR, "TR-1", "in_transit", "2027-02-01")
    intl_transfer_flow.advance_transfer(db, ACTOR, "TR-1", "customs_hold", "2027-02-03")
    rejected = intl_transfer_flow.advance_transfer(
        db, ACTOR, "TR-1", "rejected", "2027-02-06", note="goods refused entry"
    )
    assert rejected["status"] == "rejected"
    with pytest.raises(StateError, match="cannot move from rejected"):
        intl_transfer_flow.advance_transfer(db, ACTOR, "TR-1", "received", "2027-02-09")


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_declaration_decision_before_filing_refused(db: Database) -> None:
    registry(db)
    tariffs(db)
    declared_transfer(db)
    filed_declaration(db)
    with pytest.raises(StateError, match="before it was filed"):
        intl_declarations.decide_declaration(db, REVIEWER, "DEC-1", "accepted", "2027-01-28")
    with pytest.raises(StateError, match="already filed"):
        intl_declarations.decide_declaration(
            db, ACTOR, "DEC-1", "filed", "2027-01-30", broker_ref="BRK-9"
        )


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_advance_before_ship_date_refused(db: Database) -> None:
    registry(db)
    tariffs(db)
    declared_transfer(db)
    filed_declaration(db)
    with pytest.raises(StateError, match="before shipping"):
        intl_transfer_flow.advance_transfer(db, ACTOR, "TR-1", "in_transit", "2027-01-31")
