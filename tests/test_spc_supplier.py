"""Supplier audits, scorecards and nonconformance trending."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import spc_audits, spc_ncr, spc_scorecards
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from spc_seed import SECOND, closed_audit, draft_scorecard, ncr_set, spc_world


def test_audit_score_and_grade(db: Database) -> None:
    closed_audit(db)
    audit = spc_audits.get_audit(db, "AUD-1")
    assert audit["score_bps"] == 9200
    assert audit["grade"] == "A"
    assert audit["status"] == "closed"
    assert audit["closed_by"] == SECOND
    detail = spc_audits.audit_detail(db, "AUD-1")
    assert [row["section"] for row in detail["sections"]] == [
        "process control",
        "traceability",
    ]


def test_audit_critical_findings_cap_grade(db: Database) -> None:
    spc_audits.add_audit(db, ACTOR, "AUD-C", "SUP-09", "system", "sam", "2027-03-01")
    spc_audits.add_audit_section(db, ACTOR, "AUD-C", "documentation", 48, 50)
    with pytest.raises(ConflictError, match="second person"):
        spc_audits.close_audit(db, ACTOR, "AUD-C", "2027-03-05")
    with pytest.raises(ValidationError, match="corrective action"):
        spc_audits.close_audit(db, SECOND, "AUD-C", "2027-03-05", critical_count=1)
    closed = spc_audits.close_audit(
        db,
        SECOND,
        "AUD-C",
        "2027-03-05",
        critical_count=1,
        corrective_action="segregate nonconforming stock",
    )
    assert closed["score_bps"] == 9600
    assert closed["grade"] == "C"
    spc_audits.add_audit(db, ACTOR, "AUD-D", "SUP-10", "product", "sam", "2027-03-01")
    spc_audits.add_audit_section(db, ACTOR, "AUD-D", "labelling", 49, 50)
    closed = spc_audits.close_audit(
        db,
        SECOND,
        "AUD-D",
        "2027-03-05",
        critical_count=3,
        corrective_action="stop-ship and re-audit",
    )
    assert closed["grade"] == "D"


def test_scorecard_composite_exact(db: Database) -> None:
    closed_audit(db)
    draft_scorecard(db)
    card = spc_scorecards.get_scorecard(db, "SC-1")
    assert card["ppm"] == 2000
    assert card["quality_bps"] == 9890
    assert card["delivery_bps"] == 9500
    assert card["audit_bps"] == 9200
    assert card["composite_bps"] == 9635
    assert card["grade"] == "A"
    with pytest.raises(ConflictError, match="already has scorecard"):
        draft_scorecard(db, code="SC-2")
    with pytest.raises(ConflictError, match="second person"):
        spc_scorecards.finalise_scorecard(db, ACTOR, "SC-1", "2027-04-05")
    finalised = spc_scorecards.finalise_scorecard(db, SECOND, "SC-1", "2027-04-05")
    assert finalised["status"] == "finalised"


def test_scorecard_without_audit_renormalises(db: Database) -> None:
    card = spc_scorecards.add_scorecard(
        db,
        ACTOR,
        "SC-NA",
        "SUP-02",
        "2027-01-01",
        "2027-03-31",
        lots_received=50,
        lots_rejected=5,
        units_received=10000,
        defects=500,
        deliveries=20,
        deliveries_on_time=16,
    )
    # Quality (9000 + 9500)/2 = 9250; composite (5*9250 + 3*8000)/8.
    assert card["quality_bps"] == 9250
    assert card["ppm"] == 50000
    assert card["composite_bps"] == 8781
    assert card["grade"] == "B"
    with pytest.raises(ValidationError, match="lots rejected"):
        spc_scorecards.add_scorecard(
            db,
            ACTOR,
            "SC-BAD",
            "SUP-02",
            "2027-04-01",
            "2027-06-30",
            lots_received=10,
            lots_rejected=11,
            units_received=100,
            defects=0,
            deliveries=1,
            deliveries_on_time=1,
        )


def test_ncr_lifecycle_second_person_close(db: Database) -> None:
    ncr_set(db)
    spc_ncr.move_ncr(db, ACTOR, "NCR-1", "containment", "2027-02-11")
    spc_ncr.move_ncr(db, ACTOR, "NCR-1", "corrective", "2027-02-15")
    with pytest.raises(ValidationError, match="root cause"):
        spc_ncr.move_ncr(db, SECOND, "NCR-1", "closed", "2027-03-01")
    with pytest.raises(ConflictError, match="second person"):
        spc_ncr.move_ncr(
            db,
            ACTOR,
            "NCR-1",
            "closed",
            "2027-03-01",
            root_cause="wash temperature drift",
        )
    closed = spc_ncr.move_ncr(
        db,
        SECOND,
        "NCR-1",
        "closed",
        "2027-03-01",
        root_cause="wash temperature drift",
    )
    assert closed["status"] == "closed"
    assert closed["root_cause"] == "wash temperature drift"
    with pytest.raises(StateError):
        spc_ncr.move_ncr(db, ACTOR, "NCR-1", "open", "2027-03-02")


def test_ncr_pareto_shares_sum_exactly(db: Database) -> None:
    ncr_set(db)
    rows = spc_ncr.ncr_pareto(db, "2027-02-01", "2027-03-31")
    assert [row["category"] for row in rows] == ["staining", "tearing"]
    assert rows[0]["ncrs"] == 3
    assert rows[0]["qty_affected"] == 1000
    assert rows[0]["cost_cents"] == 80000
    assert rows[0]["share_bps"] == 6000
    assert rows[1]["share_bps"] == 4000
    assert sum(row["share_bps"] for row in rows) == 10000
    assert rows[-1]["cumulative_bps"] == 10000
    assert spc_ncr.ncr_pareto(db, "2026-01-01", "2026-01-31") == []


def test_ncr_trend_and_recurrence(db: Database) -> None:
    ncr_set(db)
    spc_ncr.move_ncr(db, ACTOR, "NCR-1", "corrective", "2027-02-15")
    spc_ncr.move_ncr(db, SECOND, "NCR-1", "closed", "2027-03-01", root_cause="temperature drift")
    trend = spc_ncr.ncr_trend(db, "2027-02-01", "2027-03-31")
    assert trend["total_ncrs"] == 5
    assert trend["total_cost_cents"] == 93000
    months = {row["month"]: row for row in trend["months"]}
    assert months["2027-02"]["ncrs"] == 2
    assert months["2027-02"]["closed"] == 1
    assert months["2027-03"]["ncrs"] == 3
    assert trend["recurring"] == [{"category": "staining", "supplier_code": "SUP-01", "ncrs": 3}]


def test_overview_readiness(db: Database) -> None:
    from linenloop import spc_overview

    spc_world(db)
    closed_audit(db)
    draft_scorecard(db)
    ncr_set(db)
    overview = spc_overview.spc_overview(db, "2027-03-15")
    assert overview["active_charts"] == 1
    assert overview["overdue_calibrations"] == 0
    assert overview["draft_scorecards"] == 1
    assert overview["open_ncrs"] == 5
    assert overview["ready"] is False
    spc_scorecards.finalise_scorecard(db, SECOND, "SC-1", "2027-04-05")
    overview = spc_overview.spc_overview(db, "2027-03-15")
    assert overview["ready"] is True
    overview = spc_overview.spc_overview(db, "2028-02-01")
    assert overview["overdue_calibrations"] == 1
    assert overview["overdue_ncrs"] == 5
    assert overview["ready"] is False
