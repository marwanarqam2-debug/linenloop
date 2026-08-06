"""Depth tests: biddesk listings, guards and report branches.

Seed world: one healthcare opportunity in writing behind a decided
6600-bps scorecard, an approved quality block and an incumbent (see
biddesk_seed). Refusals assert the typed error code and message;
long domain calls are bound with partial, one act per line.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from typing import Any

import pytest

import biddesk_seed as seed
from biddesk_seed import SECOND
from conftest import ACTOR
from linenloop import biddesk_blocks as blocks
from linenloop import biddesk_checklists as checklists
from linenloop import biddesk_competitors as competitors
from linenloop import biddesk_decisions as decisions
from linenloop import biddesk_lessons as lessons
from linenloop import biddesk_library as library
from linenloop import biddesk_opportunities as opps
from linenloop import biddesk_reports as reports
from linenloop import biddesk_reviews as reviews
from linenloop import biddesk_scorecards as cards
from linenloop import biddesk_submissions as subs
from linenloop.db import Database, Row
from linenloop.errors import ConflictError, LinenloopError, StateError, ValidationError

OUR_PRICE = seed.OUR_PRICE_CENTS
_CODES = {StateError: "state", ConflictError: "conflict", ValidationError: "validation"}
Fn = Callable[..., Any]


def _refused(error: type[LinenloopError], match: str, fn: Fn, *a: Any, **k: Any) -> None:
    with pytest.raises(error, match=match) as exc_info:
        fn(*a, **k)
    assert exc_info.value.code == _CODES[error]


_state = partial(_refused, StateError)
_conflict = partial(_refused, ConflictError)
_invalid = partial(_refused, ValidationError)


def _codes(rows: list[Row]) -> list[Any]:
    return [row["code"] for row in rows]


def _lesson(db: Database, code: str, title: str, kind: str, **k: Any) -> Row:
    return lessons.add_lesson(db, ACTOR, code, "REV-1", title, kind, "TEAM", "2027-04-15", **k)


def _version(db: Database, code: str, block: str, body: str) -> Row:
    return library.add_version(db, ACTOR, code, block, body, "2027-09-01", "2028-03-01")


def _hotel_opp(db: Database) -> None:
    """OPP-2: spotted hospitality, 5,000,000 cents at 3000 bps."""
    add = partial(opps.add_opportunity, db, ACTOR, "OPP-2", "Hotel linen", "BUYER-H")
    add("hospitality", 5_000_000, 24, "2027-03-20", "2027-02-01", "BID-TEAM", 3000)


def test_biddesk_listings_filter_exactly(db: Database) -> None:
    seed.biddesk_world(db)
    seed.ready_checklist(db)
    _hotel_opp(db)
    competitors.add_competitor(db, ACTOR, "RIV-2", "Hotel rival", sector_focus="hospitality")
    competitors.set_competitor_status(db, ACTOR, "RIV-2", "watch")
    rows = opps.list_opportunities(db, status="writing", sector_name="healthcare", owner="BID-TEAM")
    assert _codes(rows) == ["OPP-1"]
    assert _codes(opps.list_opportunities(db, status="spotted")) == ["OPP-2"]
    open_rows = opps.open_opportunities(db)
    assert _codes(open_rows) == ["OPP-1", "OPP-2"]  # deadline order
    # 12,000,000 at 4000 bps and 5,000,000 at 3000 bps, weighted exactly.
    assert [r["weighted_value_cents"] for r in open_rows] == [4_800_000, 1_500_000]
    rows = checklists.list_checklists(db, status="ready", opportunity_code="OPP-1")
    assert _codes(rows) == ["CHK-1"]
    assert checklists.list_checklists(db, status="draft") == []
    rows = cards.list_scorecards(db, status="decided", opportunity_code="OPP-1")
    assert _codes(rows) == ["SC-1"]
    rows = competitors.list_competitors(db, status="watch", sector_focus="hospitality")
    assert _codes(rows) == ["RIV-2"]
    rows = competitors.list_competitors(db, status="active", sector_focus="healthcare")
    assert _codes(rows) == ["RIV-1"]
    # No block filter: every version, here just the approved quality text.
    assert _codes(library.list_versions(db, status="approved")) == ["BLK-QUAL-V1"]
    funnel = {row["stage"]: row for row in reports.stage_funnel(db)}
    writing = funnel["writing"]
    assert (writing["opportunities"], writing["estimated_value_cents"]) == (1, 12_000_000)
    assert writing["weighted_value_cents"] == 4_800_000
    assert funnel["spotted"]["weighted_value_cents"] == 1_500_000
    assert funnel["won"]["opportunities"] == 0 and funnel["lost"]["opportunities"] == 0
    # A ready checklist inside the window is not a deadline risk...
    assert reports.deadline_risk(db, "2027-02-20", 14) == []
    # ...until it is sent back: then it is unfinished, nine days out.
    subs.move_checklist(db, ACTOR, "CHK-1", "in_progress")
    risks = reports.deadline_risk(db, "2027-02-20", 14)
    assert [(r["code"], r["risk"], r["days_to_deadline"]) for r in risks] == [
        ("OPP-1", "unfinished", 9)
    ]
    # Competitor status cycle: retire, refused intel, reinstate to watch.
    set_status = partial(competitors.set_competitor_status, db, ACTOR, "RIV-2")
    assert set_status("retired")["status"] == "retired"
    add_intel = partial(competitors.add_intel, db, ACTOR, "RIV-2", "2027-01-16")
    _state("is retired; reinstate to watch first", add_intel, "capacity", 5000, "visit")
    assert set_status("watch")["status"] == "watch"
    intel = add_intel("capacity", 5000, "visit")  # no opportunity: zero gap
    assert intel["opportunity_code"] is None
    assert (intel["gap_to_estimate_cents"], intel["gap_to_estimate_bps"]) == (0, 0)
    # The outcome stamp refuses a bid that was never submitted.
    spotted = opps.get_opportunity(db, "OPP-2")
    apply_outcome = partial(opps.apply_outcome, db, ACTOR, spotted, "won", "2027-03-01")
    _state("only a submitted bid can be won or lost", apply_outcome, 5_000_000, 5_000_000)
    assert opps.get_opportunity(db, "OPP-2")["stage"] == "spotted"


def test_checklist_and_item_guards(db: Database) -> None:
    seed.biddesk_world(db)
    seed.ready_checklist(db)
    add_item = partial(checklists.add_item, db, ACTOR)
    move_item = partial(checklists.move_item, db, ACTOR)
    # A ready checklist's items are frozen, for adding and for moving.
    _state("items are frozen", add_item, "CHK-1", "Late", "document", "TEAM", "2027-02-20")
    _state("items are frozen", move_item, "CHK-1", "Price schedule", "pending")
    # The bound library block cannot retire under the open checklist.
    _state("is on 1 open checklist item", blocks.set_block_status, db, ACTOR, "BLK-QUAL", "retired")
    assert blocks.get_block(db, "BLK-QUAL")["status"] == "approved"
    _hotel_opp(db)  # spotted: checklists open only while writing or reviewing
    add_list = partial(checklists.add_checklist, db, ACTOR, "CHK-9", "OPP-2", "2027-03-15")
    _state("checklists open while writing", add_list)
    checklists.add_checklist(db, ACTOR, "CHK-2", "OPP-1", "2027-02-25")
    _invalid("is after the deadline", add_item, "CHK-2", "Price", "pricing", "TEAM", "2027-02-26")
    add_item("CHK-2", "Price", "pricing", "TEAM", "2027-02-20")
    _conflict("already has item", add_item, "CHK-2", "Price", "pricing", "TEAM", "2027-02-20")
    _invalid("has no item", move_item, "CHK-2", "Signed", "done", on="2027-02-18", evidence="filed")
    _state("is already pending", move_item, "CHK-2", "Price", "pending")
    move_item("CHK-2", "Price", "done", on="2027-02-18", evidence="filed")
    _state("cannot move from done to blocked", move_item, "CHK-2", "Price", "blocked")


def test_submission_readiness_guards(db: Database) -> None:
    seed.biddesk_world(db)
    checklists.add_checklist(db, ACTOR, "CHK-1", "OPP-1", "2027-02-25")
    move = partial(subs.move_checklist, db)
    submit = partial(subs.submit_checklist, db, ACTOR, "CHK-1", "2027-02-22", "PORTAL-9")
    _state("submitted via checklist-submit", move, ACTOR, "CHK-1", "submitted")
    _state("is already draft", move, ACTOR, "CHK-1", "draft")
    _state("cannot move from draft to ready", move, ACTOR, "CHK-1", "ready", on="2027-02-21")
    _state("is draft, not ready", submit, OUR_PRICE)
    add_item = partial(checklists.add_item, db, ACTOR, "CHK-1")
    for title, kind in [("Price", "pricing"), ("Signed", "signature")]:
        add_item(title, kind, "TEAM", "2027-02-20")
    add_item("Photos", "document", "TEAM", "2027-02-20", required=False)
    move(ACTOR, "CHK-1", "in_progress")
    _invalid("approving a checklist ready needs its date", move, SECOND, "CHK-1", "ready")
    _conflict("is after the deadline", move, SECOND, "CHK-1", "ready", on="2027-02-26")
    move_item = partial(checklists.move_item, db, ACTOR, "CHK-1")
    move_item("Price", "done", on="2027-02-18", evidence="filed")
    move_item("Photos", "blocked")
    _state("has blocked items: Photos", move, SECOND, "CHK-1", "ready", on="2027-02-21")
    move_item("Photos", "pending")
    _state("required items not done: Signed", move, SECOND, "CHK-1", "ready", on="2027-02-21")
    move_item("Signed", "done", on="2027-02-18", evidence="filed")
    _state("optional items still open: Photos", move, SECOND, "CHK-1", "ready", on="2027-02-21")
    move_item("Photos", "waived")
    ready = move(SECOND, "CHK-1", "ready", on="2027-02-21")
    assert (ready["status"], ready["approved_by"]) == ("ready", SECOND)
    # An empty checklist cannot be approved, and fails only past its deadline.
    checklists.add_checklist(db, ACTOR, "CHK-2", "OPP-1", "2027-02-25")
    move(ACTOR, "CHK-2", "in_progress")
    _state("checklist CHK-2 has no items", move, SECOND, "CHK-2", "ready", on="2027-02-21")
    _invalid("failing a checklist needs the date", move, ACTOR, "CHK-2", "failed")
    _invalid("only after its deadline", move, ACTOR, "CHK-2", "failed", on="2027-02-25")
    assert move(ACTOR, "CHK-2", "failed", on="2027-02-26")["status"] == "failed"
    # A withdrawn bid cannot be submitted even from a ready checklist.
    opps.move_opportunity(db, ACTOR, "OPP-1", "withdrawn")
    _state("only a bid being written or reviewed", submit, OUR_PRICE)


def test_scorecard_decision_guards(db: Database) -> None:
    seed.opportunity(db)  # spotted: scorecards open while qualifying or scoring
    _state("scorecards open while", cards.add_scorecard, db, ACTOR, "SC-1", "OPP-1", 6000)
    opps.move_opportunity(db, ACTOR, "OPP-1", "qualifying")
    cards.add_scorecard(db, ACTOR, "SC-1", "OPP-1", 6000)
    decide = partial(decisions.decide_scorecard, db, SECOND, "SC-1")
    _state("is draft, not scored", decide, "bid", "2027-01-20", "too soon")
    add_criterion = partial(cards.add_criterion, db, ACTOR, "SC-1")
    scores = {"capability": 3000, "margin": 2000, "capacity": 3000, "competition": 2000}
    for criterion, score in scores.items():
        add_criterion(criterion, 2500, score, "evidence")
    scored = cards.score_scorecard(db, ACTOR, "SC-1")
    assert (scored["total_score_bps"], scored["recommendation"]) == (2500, "no_bid")
    conditional = partial(decide, "conditional", "2027-01-20", "maybe", conditions="shift")
    _conflict("conditional is not available", conditional)
    _invalid("conditions belong only", decide, "no_bid", "2027-01-20", "weak", conditions="none")
    _conflict("is past the deadline 2027-03-01", decide, "no_bid", "2027-03-02", "late")
    assert decide("no_bid", "2027-01-20", "weak")["decision"] == "no_bid"
    _state("it cannot be voided", decisions.void_scorecard, db, ACTOR, "SC-1", "changed mind")
    _state("is decided, not draft", cards.score_scorecard, db, ACTOR, "SC-1")


def test_library_retired_block_guards(db: Database) -> None:
    seed.biddesk_world(db)
    _version(db, "BLK-QUAL-V2", "BLK-QUAL", "Revised quality answer.")
    usable = partial(library.require_usable_version, db)
    _state("is approved, not draft", library.reject_version, db, SECOND, "BLK-QUAL-V1", "stale")
    _conflict("only approved text ships", usable, "BLK-QUAL-V2", "2027-02-01", "healthcare")
    assert blocks.set_block_status(db, ACTOR, "BLK-QUAL", "retired")["status"] == "retired"
    _state("is retired; reinstate", _version, db, "BLK-QUAL-V3", "BLK-QUAL", "More text.")
    approve = partial(library.approve_version, db, SECOND, "BLK-QUAL-V2")
    _state("library block BLK-QUAL is retired", approve, "2027-02-01")
    _conflict("is not approved", usable, "BLK-QUAL-V1", "2027-02-01", "healthcare")
    blocks.set_block_status(db, ACTOR, "BLK-QUAL", "draft")
    approved = approve("2027-02-01")
    assert (approved["status"], approved["version_no"]) == ("approved", 2)
    _conflict("scoped to healthcare", usable, "BLK-QUAL-V2", "2027-02-02", "hospitality")
    assert usable("BLK-QUAL-V2", "2027-02-02", "healthcare")["code"] == "BLK-QUAL-V2"


def test_won_review_reconciliation_and_reports(db: Database) -> None:
    seed.submitted_bid(db)
    add_review = partial(reviews.add_review, db, ACTOR, "REV-1", "OPP-1", "won", "2027-03-15")
    win = partial(add_review, "quality", OUR_PRICE, 9000, 7000, winning_price_cents=10_000_000)
    _conflict("winning price is our price", win)
    _invalid("a win is not explained by price", add_review, "price", OUR_PRICE, 9000, 7000)
    review = add_review("quality", OUR_PRICE, 9000, 7000)
    assert (review["winning_price_cents"], review["price_gap_cents"]) == (OUR_PRICE, 0)
    health = {row["group"]: row for row in reports.win_rate_report(db)}["healthcare"]
    assert (health["won"], health["decided"], health["win_rate_bps"]) == (1, 1, 10000)
    assert health["won_value_cents"] == OUR_PRICE
    rows = reviews.list_reviews(db, outcome="won", reason="quality", sector_name="healthcare")
    assert _codes(rows) == ["REV-1"]
    assert reviews.list_reviews(db, outcome="lost") == []
    detail = reviews.review_detail(db, "REV-1")
    assert detail["lessons"] == []
    assert detail["estimate_gap_cents"] == -500_000  # 11,500,000 vs a 12,000,000 estimate
    add_second = partial(reviews.add_review, db, ACTOR, "REV-2", "OPP-1", "won", "2027-03-16")
    _state("only a submitted bid", add_second, "quality", OUR_PRICE, 9000, 7000)


def test_lesson_guards_and_library_proof(db: Database) -> None:
    seed.lost_review(db)  # REV-1, reviewed 2027-03-15
    move = partial(lessons.move_lesson, db, ACTOR)
    _invalid("must name its block", _lesson, db, "LES-X", "Fix text", "update_block")
    _invalid(
        "only update_block lessons name a block",
        _lesson,
        db,
        "LES-X",
        "Fix price",
        "pricing",
        block_code="BLK-QUAL",
    )
    _lesson(db, "LES-1", "Review pricing", "pricing")
    _lesson(db, "LES-2", "Sharpen quality", "update_block", block_code="BLK-QUAL")
    _lesson(db, "LES-3", "Write capacity answer", "new_block")
    rows = lessons.list_lessons(db, status="open", action_kind="pricing", owner="TEAM")
    assert _codes(rows) == ["LES-1"]
    _state("is already open", move, "LES-1", "open")
    _invalid("needs its completion date", move, "LES-1", "done")
    complete = partial(move, "LES-1", "done", on="2027-04-01", resulting_version_code="BLK-QUAL-V1")
    _invalid("only library lessons complete against", complete)
    start = partial(move, "LES-1", "in_progress", resulting_version_code="BLK-QUAL-V1")
    _invalid("named only when completing", start)
    move("LES-1", "in_progress")
    done = move("LES-1", "done", on="2027-04-01")
    assert (done["status"], done["completed_by"]) == ("done", ACTOR)
    _state("cannot move from done to in_progress", move, "LES-1", "in_progress")
    # Library proof: draft, wrong-block and non-first versions all refuse.
    _version(db, "BLK-QUAL-V2", "BLK-QUAL", "We publish monthly audit scores.")
    prove = partial(move, "LES-2", "done", on="2027-04-01", resulting_version_code="BLK-QUAL-V2")
    _conflict("is draft, not approved", prove)
    blocks.add_block(db, ACTOR, "BLK-CAP", "Capability", "capability", "TEAM")
    _version(db, "BLK-CAP-V1", "BLK-CAP", "Two plants, forty routes.")
    library.approve_version(db, SECOND, "BLK-CAP-V1", "2027-04-01")
    prove = partial(move, "LES-2", "done", on="2027-04-02", resulting_version_code="BLK-CAP-V1")
    _conflict("belongs to BLK-CAP, not BLK-QUAL", prove)
    library.approve_version(db, SECOND, "BLK-QUAL-V2", "2027-04-01")
    prove = partial(move, "LES-3", "done", on="2027-04-02", resulting_version_code="BLK-QUAL-V2")
    _conflict("completes against version 1, not 2", prove)
    done = move("LES-2", "done", on="2027-04-02", resulting_version_code="BLK-QUAL-V2")
    assert done["resulting_version_code"] == "BLK-QUAL-V2"
    detail = reviews.review_detail(db, "REV-1")
    assert [(r["code"], r["status"]) for r in detail["lessons"]] == [
        ("LES-1", "done"),
        ("LES-2", "done"),
        ("LES-3", "open"),
    ]
    assert detail["estimate_gap_cents"] == -500_000
