"""Measurement system analysis: gauge R&R and bias, exact bands."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import spc_bias, spc_gauges, spc_msa
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from spc_seed import SECOND, bias_study, msa_study, spc_world


def test_gauge_rr_variance_components(db: Database) -> None:
    spc_world(db)
    msa_study(db)
    study = spc_msa.get_msa_study(db, "MSA-1")
    assert study["part_count"] == 3
    assert study["operator_count"] == 2
    assert study["trial_count"] == 3
    # Components 100 / 800 / 1000000 milli^2 by construction.
    assert study["ev_milli"] == 10
    assert study["av_milli"] == 28
    assert study["grr_milli"] == 30
    assert study["pv_milli"] == 1000
    assert study["tv_milli"] == 1000
    assert study["grr_bps"] == 300
    assert study["grr_tolerance_bps"] == 900
    assert study["ndc"] == 47
    assert study["verdict"] == "acceptable"
    assert study["status"] == "analysed"


def test_gauge_rr_approval_and_certificate_linkage(db: Database) -> None:
    spc_world(db)
    msa_study(db)
    with pytest.raises(ConflictError, match="second person"):
        spc_msa.approve_msa(db, ACTOR, "MSA-1", "2027-02-12")
    approved = spc_msa.approve_msa(db, SECOND, "MSA-1", "2027-02-12")
    assert approved["status"] == "approved"
    cert = spc_gauges.add_calibration(
        db,
        ACTOR,
        "CAL-2",
        "G-1",
        "CERT-2028-001",
        "Northgate Labs",
        "2028-01-05",
        "2028-12-31",
        msa_study_code="MSA-1",
    )
    assert cert["msa_study_code"] == "MSA-1"
    spc_gauges.add_gauge(db, ACTOR, "G-3", "Other meter", "ph_meter", "SN-300", 10)
    with pytest.raises(ValidationError, match="different gauge"):
        spc_gauges.add_calibration(
            db,
            ACTOR,
            "CAL-3",
            "G-3",
            "CERT-X",
            "Lab",
            "2028-01-05",
            "2028-12-31",
            msa_study_code="MSA-1",
        )


def test_gauge_rr_refuses_unbalanced_design(db: Database) -> None:
    spc_world(db)
    spc_msa.add_msa_study(db, ACTOR, "MSA-U", "Unbalanced", "G-1", "alkalinity", "2027-02-10")
    readings = [
        (part, operator, trial, 10000 + part * 100 + trial)
        for part in (1, 2)
        for operator in ("OP-A", "OP-B")
        for trial in (1, 2)
    ]
    spc_msa.add_msa_readings(db, ACTOR, "MSA-U", readings[:-1])
    with pytest.raises(ValidationError, match="balanced"):
        spc_msa.analyse_msa(db, ACTOR, "MSA-U", "2027-02-11")
    with pytest.raises(ConflictError, match="already has"):
        spc_msa.add_msa_readings(db, ACTOR, "MSA-U", [readings[0]])


def test_gauge_rr_unacceptable_when_operators_disagree(db: Database) -> None:
    spc_world(db)
    spc_msa.add_msa_study(
        db,
        ACTOR,
        "MSA-BAD",
        "Operator chaos",
        "G-1",
        "alkalinity",
        "2027-02-10",
        tolerance_milli=2000,
    )
    readings: list[tuple[int, str, int, int]] = []
    for part, base in ((1, 9900), (2, 10000), (3, 10100)):
        for operator, offset in (("OP-A", -400), ("OP-B", 400)):
            for trial in (1, 2):
                readings.append((part, operator, trial, base + offset + trial))
    spc_msa.add_msa_readings(db, ACTOR, "MSA-BAD", readings)
    study = spc_msa.analyse_msa(db, ACTOR, "MSA-BAD", "2027-02-11")
    assert study["verdict"] == "unacceptable"
    assert study["grr_bps"] > 3000
    with pytest.raises(StateError, match="re-analysed"):
        spc_msa.analyse_msa(db, ACTOR, "MSA-BAD", "2027-02-12")


def test_bias_and_linearity_exact(db: Database) -> None:
    spc_world(db)
    bias_study(db)
    study = spc_bias.get_bias_study(db, "BIAS-1")
    assert study["level_count"] == 3
    assert study["reading_count"] == 6
    assert study["slope_bps"] == 10300
    assert study["intercept_milli"] == -300
    assert study["max_abs_bias_milli"] == 60
    assert study["max_bias_bps"] == 300
    assert study["linearity_milli"] == 120
    assert study["linearity_bps"] == 600
    assert study["verdict"] == "acceptable"
    levels = spc_bias.level_biases(db, "BIAS-1")
    assert [row["bias_milli"] for row in levels] == [-60, 0, 60]


def test_bias_unrated_without_tolerance_and_refusals(db: Database) -> None:
    spc_world(db)
    spc_bias.add_bias_study(db, ACTOR, "BIAS-U", "Unrated", "G-1", "alkalinity", "2027-02-12")
    spc_bias.add_bias_readings(
        db,
        ACTOR,
        "BIAS-U",
        [(8000, 1, 8000), (8000, 2, 8020), (10000, 1, 10000), (10000, 2, 10020)],
    )
    with pytest.raises(ValidationError, match="three reference levels"):
        spc_bias.analyse_bias(db, ACTOR, "BIAS-U", "2027-02-13")
    spc_bias.add_bias_readings(db, ACTOR, "BIAS-U", [(12000, 1, 12000), (12000, 2, 12020)])
    study = spc_bias.analyse_bias(db, ACTOR, "BIAS-U", "2027-02-13")
    assert study["verdict"] == "unrated"
    assert study["max_bias_bps"] == 0
    assert study["slope_bps"] == 10000
