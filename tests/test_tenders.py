"""Tender opportunities, bid/no-bid scoring, checklist, intel, win/loss."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_customer
from linenloop import tender_documents, tender_intel, tenders
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError


def _tender(db: Database, code: str = "T-1", **kwargs: object) -> None:
    tenders.add_tender(
        db, ACTOR, code, "Hotel group linen", "2027-03-01", prospect_name="Grand Hotels", **kwargs
    )  # type: ignore[arg-type]


def _scored(db: Database, code: str = "T-1", scores: tuple[int, int, int] = (80, 70, 60)) -> None:
    for criterion, weight, score in zip(
        ("strategic_fit", "margin_potential", "capacity"), (4000, 3000, 3000), scores, strict=True
    ):
        tenders.score_tender(db, ACTOR, code, criterion, weight, score)


def _submitted(db: Database, code: str) -> None:
    _tender(db, code)
    _scored(db, code)
    tenders.decide_bid(db, ACTOR, code, "bid")
    tender_documents.add_document(db, ACTOR, code, "FORM-1", "Tender form")
    tender_documents.set_document_status(db, ACTOR, code, "FORM-1", "drafted")
    tender_documents.set_document_status(db, ACTOR, code, "FORM-1", "reviewed")
    tender_documents.set_document_status(db, ACTOR, code, "FORM-1", "submitted", on="2027-02-20")
    tenders.set_tender_status(db, ACTOR, code, "submitted", on="2027-02-21")


def test_add_tender_prospect_and_customer(db: Database) -> None:
    make_customer(db)
    tender = tenders.add_tender(
        db,
        ACTOR,
        "T-1",
        "Hotel group",
        "2027-03-01",
        customer_code="HTL-01",
        estimated_annual_value_cents=12000000,
        estimated_pieces=60000,
        term_months=36,
        owner="sam",
    )
    assert tender["status"] == "identified" and tender["customer_code"] == "HTL-01"
    assert tender["estimated_annual_value_cents"] == 12000000
    with pytest.raises(ConflictError, match="already exists"):
        _tender(db)
    with pytest.raises(ValidationError, match="customer or a prospect"):
        tenders.add_tender(db, ACTOR, "T-2", "Nameless", "2027-03-01")
    with pytest.raises(NotFoundError, match="no such customer"):
        tenders.add_tender(db, ACTOR, "T-3", "Ghost", "2027-03-01", customer_code="NOPE-1")
    with pytest.raises(ValidationError, match="sector"):
        _tender(db, "T-4", sector="castle")


def test_bid_scoring_exact_weighted_score(db: Database) -> None:
    _tender(db)
    assessment = tenders.bid_assessment(db, "T-1")
    assert assessment["recommendation"] == "undecided"
    assert assessment["weight_total_bps"] == 0 and assessment["bid_score_bps"] is None
    _scored(db)
    assessment = tenders.bid_assessment(db, "T-1")
    # (4000*80 + 3000*70 + 3000*60) / 100 = 7100 bps.
    assert assessment["bid_score_bps"] == 7100
    assert assessment["recommendation"] == "bid" and assessment["weights_complete"]
    decided = tenders.decide_bid(db, ACTOR, "T-1", "bid")
    assert decided["status"] == "preparing" and decided["bid_score_bps"] == 7100
    assert decided["override"] is False


def test_bid_decision_requires_complete_weights_and_records_override(db: Database) -> None:
    _tender(db)
    tenders.score_tender(db, ACTOR, "T-1", "capacity", 5000, 90)
    with pytest.raises(StateError, match="weights sum to 5000"):
        tenders.decide_bid(db, ACTOR, "T-1", "bid")
    tenders.score_tender(db, ACTOR, "T-1", "strategic_fit", 5000, 30)
    assessment = tenders.bid_assessment(db, "T-1")
    assert assessment["bid_score_bps"] == 6000  # exactly at threshold: bid
    assert assessment["recommendation"] == "bid"
    decided = tenders.decide_bid(db, ACTOR, "T-1", "no_bid")
    assert decided["status"] == "no_bid" and decided["override"] is True


@pytest.mark.parametrize(
    "criterion,weight,score",
    [
        ("luck", 1000, 50),
        ("capacity", 0, 50),
        ("capacity", 10001, 50),
        ("capacity", 1000, 101),
        ("capacity", 1000, -1),
    ],
)
def test_score_validation(db: Database, criterion: str, weight: int, score: int) -> None:
    _tender(db)
    with pytest.raises(ValidationError):
        tenders.score_tender(db, ACTOR, "T-1", criterion, weight, score)


def test_rescoring_replaces_criterion(db: Database) -> None:
    _tender(db)
    tenders.score_tender(db, ACTOR, "T-1", "capacity", 10000, 40)
    assert tenders.bid_assessment(db, "T-1")["bid_score_bps"] == 4000
    tenders.score_tender(db, ACTOR, "T-1", "capacity", 10000, 75)
    assert tenders.bid_assessment(db, "T-1")["bid_score_bps"] == 7500
    assert len(tenders.list_scores(db, "T-1")) == 1


def test_checklist_gates_submission(db: Database) -> None:
    _tender(db)
    _scored(db)
    tenders.decide_bid(db, ACTOR, "T-1", "bid")
    tender_documents.add_document(
        db, ACTOR, "T-1", "PRICE", "Pricing schedule", kind="pricing", due_on="2027-02-01"
    )
    tender_documents.add_document(
        db, ACTOR, "T-1", "REFS", "References", kind="reference", required=False
    )
    summary = tender_documents.checklist_summary(db, "T-1", as_of="2027-02-10")
    assert summary["ready_to_submit"] is False and summary["overdue"] == ["PRICE"]
    assert summary["days_to_deadline"] == 19
    with pytest.raises(StateError, match="required documents outstanding: PRICE"):
        tenders.set_tender_status(db, ACTOR, "T-1", "submitted")
    with pytest.raises(StateError, match="cannot move from pending to submitted"):
        tender_documents.set_document_status(db, ACTOR, "T-1", "PRICE", "submitted")
    tender_documents.set_document_status(db, ACTOR, "T-1", "PRICE", "waived", on="2027-02-11")
    assert tender_documents.checklist_summary(db, "T-1")["ready_to_submit"] is True
    submitted = tenders.set_tender_status(db, ACTOR, "T-1", "submitted", on="2027-02-12")
    assert submitted["submitted_on"] == "2027-02-12"


def test_status_transitions_and_outcome_gate(db: Database) -> None:
    _submitted(db, "T-1")
    with pytest.raises(StateError, match="record the outcome"):
        tenders.set_tender_status(db, ACTOR, "T-1", "won")
    with pytest.raises(StateError, match="cannot move from submitted to preparing"):
        tenders.set_tender_status(db, ACTOR, "T-1", "preparing")
    shortlisted = tenders.set_tender_status(db, ACTOR, "T-1", "shortlisted")
    assert shortlisted["status"] == "shortlisted"


def test_pipeline_orders_by_deadline_and_flags_overdue(db: Database) -> None:
    tenders.add_tender(db, ACTOR, "T-LATE", "Late", "2027-01-01", prospect_name="A")
    tenders.add_tender(db, ACTOR, "T-SOON", "Soon", "2027-02-01", prospect_name="B")
    rows = tenders.tender_pipeline(db, as_of="2027-01-15")
    assert [r["code"] for r in rows] == ["T-LATE", "T-SOON"]
    assert rows[0]["overdue_deadline"] is True and rows[0]["days_to_deadline"] == -14
    assert rows[1]["overdue_deadline"] is False


def test_competitor_intel_latest_position(db: Database) -> None:
    _tender(db)
    tender_intel.add_competitor(db, ACTOR, "RIVAL", "Rival Laundry", typical_discount_bps=800)
    tender_intel.record_intel(
        db, ACTOR, "T-1", "RIVAL", 9000000, 3000, source="corridor", observed_on="2027-01-05"
    )
    tender_intel.record_intel(
        db, ACTOR, "T-1", "RIVAL", 8100000, 9000, source="award notice", observed_on="2027-02-01"
    )
    position = tender_intel.competitor_position(db, "T-1", 9000000)
    assert len(position) == 1
    assert position[0]["estimated_price_cents"] == 8100000  # latest only
    assert position[0]["gap_cents"] == 900000
    assert position[0]["gap_bps"] == 1111  # 900000*10000//8100000
    assert position[0]["cheaper_than_us"] is True
    record = tender_intel.competitor_record(db, "RIVAL")
    assert record["intel_observations"] == 2 and record["tenders_observed"] == 1


def test_outcome_and_win_loss_analysis_exact(db: Database) -> None:
    tender_intel.add_competitor(db, ACTOR, "RIVAL", "Rival Laundry")
    for code in ("T-W1", "T-W2", "T-L1"):
        _submitted(db, code)
    won = tender_intel.record_outcome(
        db,
        ACTOR,
        "T-W1",
        "won",
        our_price_cents=8000000,
        annual_cost_cents=6400000,
        decided_on="2027-03-10",
    )
    assert won["margin_bps"] == 2000
    tender_intel.record_outcome(
        db,
        ACTOR,
        "T-W2",
        "won",
        our_price_cents=4000000,
        annual_cost_cents=3000000,
        decided_on="2027-03-11",
    )
    lost = tender_intel.record_outcome(
        db,
        ACTOR,
        "T-L1",
        "lost",
        our_price_cents=9000000,
        winning_price_cents=8100000,
        winning_competitor_code="RIVAL",
        reasons="price",
        decided_on="2027-03-12",
    )
    assert lost["winning_competitor_code"] == "RIVAL"
    assert tenders.get_tender(db, "T-L1")["status"] == "lost"
    report = tender_intel.win_loss_analysis(db, "2027-03-01", "2027-03-31")
    assert report["won"] == 2 and report["lost"] == 1
    assert report["win_rate_bps"] == 6666
    assert report["won_value_cents"] == 12000000
    assert report["average_win_margin_bps"] == 2250
    assert report["average_loss_gap_cents"] == 900000
    assert report["losses_priced_above_winner"] == 1
    assert report["by_sector"] == [{"group": "hotel", "decided": 3, "won": 2, "win_rate_bps": 6666}]
    assert report["closed_without_outcome"] == []
    with pytest.raises(StateError, match="outcomes close submitted"):
        tender_intel.record_outcome(db, ACTOR, "T-W1", "won")


def test_loss_needs_winner_or_reasons(db: Database) -> None:
    _submitted(db, "T-1")
    with pytest.raises(StateError, match="winning competitor or recorded reasons"):
        tender_intel.record_outcome(db, ACTOR, "T-1", "lost", our_price_cents=100)
    outcome = tender_intel.record_outcome(db, ACTOR, "T-1", "no_award", reasons="budget withdrawn")
    assert outcome["outcome"] == "no_award"
    assert tenders.get_tender(db, "T-1")["status"] == "withdrawn"


def test_list_tenders_filters(db: Database) -> None:
    _tender(db, "T-1")
    tenders.add_tender(
        db, ACTOR, "T-2", "Hospital", "2027-05-01", prospect_name="NHS trust", sector="hospital"
    )
    assert [r["code"] for r in tenders.list_tenders(db, sector="hospital")] == ["T-2"]
    assert [r["code"] for r in tenders.list_tenders(db, status="identified")] == ["T-1", "T-2"]
    with pytest.raises(ValidationError, match="status"):
        tenders.list_tenders(db, status="dreaming")


def test_document_duplicate_and_unknown(db: Database) -> None:
    _tender(db)
    tender_documents.add_document(db, ACTOR, "T-1", "FORM", "Form")
    with pytest.raises(ConflictError, match="already has document"):
        tender_documents.add_document(db, ACTOR, "T-1", "FORM", "Form again")
    with pytest.raises(NotFoundError, match="no document"):
        tender_documents.get_document(db, "T-1", "NOPE")


def test_standard_documents_seed_once(db: Database) -> None:
    _tender(db)
    documents = tender_documents.add_standard_documents(db, ACTOR, "T-1", due_on="2027-02-15")
    assert [d["doc_code"] for d in documents] == [
        "FINANCIALS",
        "FORM",
        "INSURANCE",
        "METHOD",
        "PRICING",
        "REFERENCES",
    ]
    tender_documents.set_document_status(db, ACTOR, "T-1", "FORM", "drafted")
    again = tender_documents.add_standard_documents(db, ACTOR, "T-1")
    assert len(again) == 6
    assert {d["doc_code"]: d["status"] for d in again}["FORM"] == "drafted"
    summary = tender_intel.intel_summary(db)
    assert summary == []


def test_expiring_tenders_window(db: Database) -> None:
    _tender(db, "T-1")  # deadline 2027-03-01
    tenders.add_tender(db, ACTOR, "T-FAR", "Far", "2027-06-01", prospect_name="B")
    rows = tender_documents.expiring_tenders(db, within_days=14, as_of="2027-02-20")
    assert [row["code"] for row in rows] == ["T-1"]
    assert rows[0]["days_to_deadline"] == 9
    assert rows[0]["checklist"]["ready_to_submit"] is True
