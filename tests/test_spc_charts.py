"""Control charts, capability and gauges: exact limits and rules."""

from __future__ import annotations

from fractions import Fraction

import pytest

from conftest import ACTOR
from linenloop import spc_capability, spc_charts, spc_gauges, spc_subgroups
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.spc_rules import evaluate_rules, p_chart_signals
from spc_seed import SECOND, capability_study, spc_world


def test_freeze_computes_exact_limits(db: Database) -> None:
    spc_world(db)
    chart = spc_charts.get_chart(db, "CH-1")
    # Pooled variance 6250: sigma 79, sigma of the mean 35.
    assert chart["center_milli"] == 10000
    assert chart["sigma_milli"] == 79
    assert chart["sigma_mean_milli"] == 35
    assert chart["ucl_milli"] == 10105
    assert chart["lcl_milli"] == 9895
    assert chart["baseline_subgroups"] == 5
    assert chart["frozen_by"] == SECOND
    assert chart["status"] == "active"


def test_freeze_is_second_person_and_needs_baseline(db: Database) -> None:
    spc_gauges.add_gauge(db, ACTOR, "G-9", "Gauge", "micrometer", "SN-9", 1)
    spc_charts.add_chart(
        db,
        ACTOR,
        "CH-9",
        "Shaft diameter",
        "LATHE-1",
        "diameter",
        "milli-mm",
        subgroup_size=2,
    )
    with pytest.raises(StateError):
        spc_subgroups.freeze_chart(db, SECOND, "CH-9", "2027-02-01")
    spc_charts.set_chart_status(db, ACTOR, "CH-9", "baseline")
    for day in ("2027-02-01", "2027-02-02", "2027-02-03", "2027-02-04"):
        spc_subgroups.add_subgroup(db, ACTOR, "CH-9", day, [9900, 10100])
    with pytest.raises(StateError, match="at least 5"):
        spc_subgroups.freeze_chart(db, SECOND, "CH-9", "2027-02-05")
    spc_subgroups.add_subgroup(db, ACTOR, "CH-9", "2027-02-05", [9900, 10100])
    with pytest.raises(ConflictError, match="second person"):
        spc_subgroups.freeze_chart(db, ACTOR, "CH-9", "2027-02-06")


def test_monitoring_subgroup_fires_rule1_and_stores_signal(db: Database) -> None:
    spc_world(db)
    quiet = spc_subgroups.add_subgroup(
        db, ACTOR, "CH-1", "2027-02-10", [9900, 9950, 10000, 10050, 10100]
    )
    assert quiet["signal_count"] == 0
    assert quiet["signals"] == []
    loud = spc_subgroups.add_subgroup(db, ACTOR, "CH-1", "2027-02-11", [10150] * 5)
    assert loud["mean_milli"] == 10150
    assert loud["signal_count"] == 1
    assert loud["signals"] == ["rule1_beyond_3sigma"]
    detail = spc_charts.chart_detail(db, "CH-1")
    assert len(detail["subgroups"]) == 7
    assert [row["rule"] for row in detail["signals"]] == ["rule1_beyond_3sigma"]
    assert detail["signals"][0]["side"] == "upper"


def test_subgroup_shape_is_enforced(db: Database) -> None:
    spc_world(db)
    with pytest.raises(ValidationError, match="subgroups of 5"):
        spc_subgroups.add_subgroup(db, ACTOR, "CH-1", "2027-02-10", [10000, 10010])
    with pytest.raises(ValidationError, match="variables chart"):
        spc_subgroups.add_p_subgroup(db, ACTOR, "CH-1", "2027-02-10", 1, 100)


def test_nelson_rules_pure() -> None:
    center, sigma_mean = 10000, 100
    means = [Fraction(10000)] * 8 + [Fraction(10050)]
    assert evaluate_rules(means, center, sigma_mean) == []
    run = [Fraction(10050)] * 9
    assert ("rule2_run_9", "upper") in evaluate_rules(run, center, sigma_mean)
    trend = [Fraction(10000 + 10 * i) for i in range(6)]
    assert ("rule3_trend_6", "upper") in evaluate_rules(trend, center, sigma_mean)
    alternating = [Fraction(10050), Fraction(9950)] * 7
    fired = evaluate_rules(alternating, center, sigma_mean)
    assert ("rule4_alternating_14", "") in fired
    assert ("rule8_eight_beyond_zone_c", "") not in fired  # 50 is inside zone C
    zone_a = [Fraction(10250), Fraction(10000), Fraction(10260)]
    assert ("rule5_two_of_three_zone_a", "upper") in evaluate_rules(zone_a, center, sigma_mean)
    zone_b = [Fraction(10150)] * 4 + [Fraction(10000), Fraction(10160)]
    assert ("rule6_four_of_five_zone_b", "upper") in evaluate_rules(zone_b[-5:], center, sigma_mean)
    stratified = [Fraction(10010)] * 15
    fired = evaluate_rules(stratified, center, sigma_mean)
    assert ("rule7_fifteen_zone_c", "") in fired
    assert ("rule2_run_9", "upper") in fired
    mixture = [Fraction(10150), Fraction(9850)] * 4
    assert ("rule8_eight_beyond_zone_c", "") in evaluate_rules(mixture, center, sigma_mean)
    # Exactly on the limit is inside; exactly on centre breaks a run.
    assert evaluate_rules([Fraction(10300)], center, sigma_mean) == []
    broken = [Fraction(10050)] * 4 + [Fraction(10000)] + [Fraction(10050)] * 4
    assert evaluate_rules(broken, center, sigma_mean) == []


def test_p_chart_limits_and_run(db: Database) -> None:
    spc_charts.add_chart(
        db,
        ACTOR,
        "CH-P",
        "Reject rate",
        "WASH-1",
        "rejects",
        "defects",
        chart_kind="p",
    )
    spc_charts.set_chart_status(db, ACTOR, "CH-P", "baseline")
    for day in ("2027-02-01", "2027-02-02", "2027-02-03", "2027-02-04", "2027-02-05"):
        spc_subgroups.add_p_subgroup(db, ACTOR, "CH-P", day, 5, 100)
    chart = spc_subgroups.freeze_chart(db, SECOND, "CH-P", "2027-02-06")
    assert chart["center_bps"] == 500
    assert chart["baseline_defects"] == 25
    assert chart["baseline_inspected"] == 500
    # 20/100 against p-bar 0.05 is far beyond three sigma.
    loud = spc_subgroups.add_p_subgroup(db, ACTOR, "CH-P", "2027-02-10", 20, 100)
    assert loud["defect_bps"] == 2000
    assert loud["signals"] == ["rule1_beyond_3sigma"]
    quiet = spc_subgroups.add_p_subgroup(db, ACTOR, "CH-P", "2027-02-11", 6, 100)
    assert quiet["signals"] == []
    assert p_chart_signals([(6, 100)], 25, 500) == []


def test_capability_indices_exact(db: Database) -> None:
    spc_world(db)
    capability_study(db)
    study = spc_capability.get_study(db, "CAP-1")
    assert study["sample_count"] == 25
    assert study["subgroup_count"] == 5
    assert study["mean_milli"] == 10000
    assert study["sigma_within_milli"] == 79
    assert study["sigma_overall_milli"] == 72
    assert study["cp_milli"] == 4216
    assert study["cpk_milli"] == 4216
    assert study["pp_milli"] == 4619
    assert study["ppk_milli"] == 4619
    assert study["observed_ppm"] == 0
    assert study["verdict"] == "capable"
    with pytest.raises(ConflictError, match="second person"):
        spc_capability.approve_study(db, ACTOR, "CAP-1", "2027-02-08")
    approved = spc_capability.approve_study(db, SECOND, "CAP-1", "2027-02-08")
    assert approved["status"] == "approved"


def test_capability_not_capable_and_observed_ppm(db: Database) -> None:
    study = spc_capability.add_capability(
        db,
        ACTOR,
        "CAP-X",
        "Off-centre",
        "WASH-1",
        9000,
        11000,
        "2027-02-07",
        [[10800, 10900, 11000, 11100, 11200]],
    )
    assert study["verdict"] == "not_capable"
    assert study["cpk_milli"] < study["cp_milli"]
    # Two of five readings beyond the USL.
    assert study["observed_ppm"] == 400000
    with pytest.raises(ValidationError, match="constant"):
        spc_capability.add_capability(
            db,
            ACTOR,
            "CAP-Y",
            "Flat",
            "WASH-1",
            9000,
            11000,
            "2027-02-07",
            [[10000, 10000]],
        )


def test_gauge_resolution_and_calibration_quarantine(db: Database) -> None:
    with pytest.raises(ValidationError, match="10:1"):
        spc_gauges.add_gauge(
            db, ACTOR, "G-BAD", "Coarse", "ruler", "SN-1", 500, tolerance_milli=2000
        )
    spc_world(db)
    with pytest.raises(ValidationError, match="cannot pass"):
        spc_gauges.add_calibration(
            db,
            ACTOR,
            "CAL-BAD",
            "G-1",
            "CERT-X",
            "Lab",
            "2027-06-01",
            "2027-12-31",
            as_left_error_milli=2500,
        )
    failed = spc_gauges.add_calibration(
        db,
        ACTOR,
        "CAL-F",
        "G-1",
        "CERT-F",
        "Lab",
        "2027-06-01",
        "2027-12-31",
        as_left_error_milli=2500,
        result="fail",
    )
    assert failed["result"] == "fail"
    assert spc_gauges.get_gauge(db, "G-1")["status"] == "quarantined"
    spc_gauges.add_calibration(
        db,
        ACTOR,
        "CAL-G",
        "G-1",
        "CERT-G",
        "Lab",
        "2027-06-15",
        "2028-06-15",
        as_left_error_milli=10,
        result="adjusted",
    )
    assert spc_gauges.get_gauge(db, "G-1")["status"] == "active"


def test_calibration_due_report(db: Database) -> None:
    spc_world(db)
    spc_gauges.add_gauge(db, ACTOR, "G-2", "Spare meter", "ph_meter", "SN-200", 10)
    rows = spc_gauges.calibration_due(db, "2027-12-15", within_days=30)
    by_gauge = {row["gauge_code"]: row for row in rows}
    assert by_gauge["G-2"]["overdue"] is True
    assert by_gauge["G-2"]["cert_no"] == ""
    assert by_gauge["G-1"]["overdue"] is False
    assert by_gauge["G-1"]["days_left"] == 16
    rows = spc_gauges.calibration_due(db, "2028-01-15", within_days=0)
    assert {row["gauge_code"] for row in rows if row["overdue"]} == {"G-1", "G-2"}
