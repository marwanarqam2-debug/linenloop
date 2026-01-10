"""Seed shapes for the SPC round: gauge, chart, studies, supplier.

Process and supplier references are coded strings, so the seed
needs no operational records -- that self-containment is the
point of the round. Actors are named per role because several
flows are second-person: sam creates and studies, jo freezes,
approves, closes and finalises. The numbers are chosen so the
exact arithmetic lands on hand-checkable values: baseline
subgroups pool to variance 6250 (sigma 79 milli, sigma of the
mean 35), the gauge R&R components are 100/800/1000000, and the
bias slope is exactly 1.03.
"""

from __future__ import annotations

from conftest import ACTOR
from linenloop import (
    spc_audits,
    spc_bias,
    spc_capability,
    spc_charts,
    spc_gauges,
    spc_msa,
    spc_ncr,
    spc_scorecards,
    spc_subgroups,
)
from linenloop.db import Database

SECOND = "jo"
BASELINE_GROUP = [9900, 9950, 10000, 10050, 10100]


def spc_world(db: Database) -> None:
    """Calibrated gauge and a frozen variables chart (centre 10000)."""
    spc_gauges.add_gauge(
        db,
        ACTOR,
        "G-1",
        "Bench pH meter",
        "ph_meter",
        "SN-100",
        10,
        tolerance_milli=2000,
    )
    spc_gauges.add_calibration(
        db,
        ACTOR,
        "CAL-1",
        "G-1",
        "CERT-2027-001",
        "Northgate Labs",
        "2027-01-05",
        "2027-12-31",
        as_found_error_milli=35,
        as_left_error_milli=5,
        uncertainty_milli=20,
        cost_cents=15000,
    )
    spc_charts.add_chart(
        db,
        ACTOR,
        "CH-1",
        "Wash alkalinity",
        "WASH-1",
        "alkalinity",
        "milli-pH",
        subgroup_size=5,
        gauge_code="G-1",
        lsl_milli=9000,
        usl_milli=11000,
        target_milli=10000,
    )
    spc_charts.set_chart_status(db, ACTOR, "CH-1", "baseline")
    for day in ("2027-02-01", "2027-02-02", "2027-02-03", "2027-02-04", "2027-02-05"):
        spc_subgroups.add_subgroup(db, ACTOR, "CH-1", day, BASELINE_GROUP)
    spc_subgroups.freeze_chart(db, SECOND, "CH-1", "2027-02-06")


def capability_study(db: Database, code: str = "CAP-1") -> None:
    """Capability from the chart baseline: Cp 4216, Pp 4619."""
    spc_capability.add_capability_from_chart(
        db,
        ACTOR,
        code,
        "Wash alkalinity capability",
        "CH-1",
        "2027-02-01",
        "2027-02-05",
        "2027-02-07",
    )


def msa_study(db: Database, code: str = "MSA-1") -> None:
    """3 parts x 2 operators x 3 trials; operator B reads +40 milli."""
    spc_msa.add_msa_study(
        db,
        ACTOR,
        code,
        "pH meter R&R",
        "G-1",
        "alkalinity",
        "2027-02-10",
        tolerance_milli=2000,
    )
    readings: list[tuple[int, str, int, int]] = []
    for part, base in ((1, 9000), (2, 10000), (3, 11000)):
        for operator, offset in (("OP-A", 0), ("OP-B", 40)):
            for trial, jitter in ((1, -10), (2, 0), (3, 10)):
                readings.append((part, operator, trial, base + offset + jitter))
    spc_msa.add_msa_readings(db, ACTOR, code, readings)
    spc_msa.analyse_msa(db, ACTOR, code, "2027-02-11")


def bias_study(db: Database, code: str = "BIAS-1") -> None:
    """References 8000/10000/12000 with bias -60/0/+60: slope 1.03."""
    spc_bias.add_bias_study(
        db,
        ACTOR,
        code,
        "pH meter bias",
        "G-1",
        "alkalinity",
        "2027-02-12",
        tolerance_milli=2000,
    )
    readings: list[tuple[int, int, int]] = []
    for reference, bias in ((8000, -60), (10000, 0), (12000, 60)):
        readings.append((reference, 1, reference + bias - 10))
        readings.append((reference, 2, reference + bias + 10))
    spc_bias.add_bias_readings(db, ACTOR, code, readings)
    spc_bias.analyse_bias(db, ACTOR, code, "2027-02-13")


def closed_audit(db: Database, code: str = "AUD-1") -> None:
    """Two sections at 46/50: score 9200 bps, grade A."""
    spc_audits.add_audit(db, ACTOR, code, "SUP-01", "process", "sam", "2027-03-01")
    spc_audits.add_audit_section(db, ACTOR, code, "process control", 46, 50)
    spc_audits.add_audit_section(db, ACTOR, code, "traceability", 46, 50)
    spc_audits.close_audit(db, SECOND, code, "2027-03-05", major_count=1, minor_count=2)


def draft_scorecard(db: Database, code: str = "SC-1") -> None:
    """Q1 scorecard against AUD-1: composite 9635 bps, grade A."""
    spc_scorecards.add_scorecard(
        db,
        ACTOR,
        code,
        "SUP-01",
        "2027-01-01",
        "2027-03-31",
        lots_received=100,
        lots_rejected=2,
        units_received=50000,
        defects=100,
        deliveries=40,
        deliveries_on_time=38,
        audit_code="AUD-1",
        cost_cents=250000,
    )


def ncr_set(db: Database) -> None:
    """Five NCRs across two categories and two months."""
    rows = (
        ("NCR-1", "staining", "SUP-01", "2027-02-10", 500, 40000),
        ("NCR-2", "staining", "SUP-01", "2027-02-20", 300, 25000),
        ("NCR-3", "staining", "SUP-01", "2027-03-05", 200, 15000),
        ("NCR-4", "tearing", "SUP-02", "2027-03-08", 100, 9000),
        ("NCR-5", "tearing", "", "2027-03-12", 50, 4000),
    )
    for code, category, supplier, opened, qty, cost in rows:
        spc_ncr.add_ncr(
            db,
            ACTOR,
            code,
            "incoming" if supplier else "process",
            category,
            opened,
            "sam",
            supplier=supplier,
            process="" if supplier else "WASH-1",
            qty_affected=qty,
            cost_cents=cost,
            due_on="2027-04-01",
        )
