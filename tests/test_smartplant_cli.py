"""Smart-plant CLI: exit codes 0 (answered), 1 (negative), 2 (unusable)."""

from __future__ import annotations

import pathlib

import pytest

from conftest import Cli
from linenloop.db import Database
from smartplant_seed import seeded, twin


def seed(cli: Cli) -> None:
    db = Database(cli.path)
    db.migrate()
    seeded(db)
    twin(db)
    db.close()


def test_sensor_and_calibration_leaves(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    assert cli("smart-plant", "sensor-show", "TEMP-1") == 0
    assert "unit=deg_c" in capsys.readouterr().out
    assert cli("smart-plant", "sensor-list", "--kind", "vibration_mm_s") == 0
    out = capsys.readouterr().out
    assert "VIB-1" in out and "TEMP-1" not in out
    assert (
        cli(
            "smart-plant",
            "sensor-add",
            "--code",
            "PH-1",
            "--plant",
            "NORTH",
            "--name",
            "Effluent pH",
            "--kind",
            "ph",
            "--min-value-milli",
            "0",
            "--max-value-milli",
            "14000",
        )
        == 0
    )
    capsys.readouterr()
    # Unknown kind and a float milli value are unusable input, exit 2.
    assert (
        cli(
            "smart-plant",
            "sensor-add",
            "--code",
            "X-1",
            "--plant",
            "NORTH",
            "--name",
            "x",
            "--kind",
            "lidar",
            "--min-value-milli",
            "0",
            "--max-value-milli",
            "10",
        )
        == 2
    )
    capsys.readouterr()
    with pytest.raises(SystemExit) as excinfo:
        cli(
            "smart-plant",
            "reading-add",
            "--sensor",
            "TEMP-1",
            "--observed-at",
            "2027-03-01T09:00:00",
            "--value-milli",
            "72.5",
        )
    assert excinfo.value.code == 2
    capsys.readouterr()
    assert (
        cli(
            "smart-plant",
            "calibration-record",
            "--sensor",
            "TEMP-1",
            "--on",
            "2027-03-02",
            "--reference-milli",
            "60000",
            "--observed-milli",
            "61500",
            "--tolerance-milli",
            "2000",
        )
        == 0
    )
    assert "drift_milli=1500" in capsys.readouterr().out
    assert cli("smart-plant", "calibration-list", "--sensor", "TEMP-1") == 0
    capsys.readouterr()
    # Calibration due is the negative answer once the date arrives.
    assert cli("smart-plant", "calibration-due", "--as-of", "2027-05-01") == 0
    capsys.readouterr()
    assert cli("smart-plant", "calibration-due", "--as-of", "2027-06-01") == 1
    capsys.readouterr()


def test_import_and_rollup_leaves(
    cli: Cli, capsys: pytest.CaptureFixture[str], tmp_path: pathlib.Path
) -> None:
    seed(cli)
    path = tmp_path / "gateway.csv"
    path.write_text(
        "sensor_code,observed_at,value_milli\n"
        "TEMP-1,2027-03-01T04:00:00,68000\n"
        "TEMP-1,not-a-time,68000\n",
        encoding="utf-8",
    )
    # Partial import: exit 1, and the batch is still inspectable.
    assert cli("smart-plant", "import-file", "--code", "IMP-1", "--path", str(path)) == 1
    out = capsys.readouterr().out
    assert "rows_imported=1" in out and "rows_failed=1" in out
    assert cli("smart-plant", "import-show", "IMP-1") == 0
    assert "status=partial" in capsys.readouterr().out
    assert cli("smart-plant", "import-failures", "IMP-1") == 0
    assert "error_code=bad_timestamp" in capsys.readouterr().out
    assert (
        cli(
            "smart-plant",
            "rollup-build",
            "--sensor",
            "TEMP-1",
            "--bucket-kind",
            "day",
            "--starts-at",
            "2027-03-01T00:00:00",
            "--ends-at",
            "2027-03-02T00:00:00",
        )
        == 0
    )
    assert "buckets_built=1" in capsys.readouterr().out
    assert cli("smart-plant", "rollup-list", "--sensor", "TEMP-1") == 0
    # Five readings now: sum 320000, mean 64000 exactly.
    assert "mean_milli=64000" in capsys.readouterr().out
    assert (
        cli(
            "smart-plant",
            "series-stats",
            "--sensor",
            "TEMP-1",
            "--starts-at",
            "2027-03-01T00:00:00",
            "--ends-at",
            "2027-03-01T05:00:00",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        cli(
            "smart-plant",
            "series-stats",
            "--sensor",
            "TEMP-1",
            "--starts-at",
            "2027-03-01T00:00:00",
            "--ends-at",
            "2027-03-01T09:00:00",
        )
        == 0
    )  # window extends past data; gaps are between readings only
    capsys.readouterr()
    assert cli("smart-plant", "reading-list", "--sensor", "TEMP-1") == 0
    capsys.readouterr()


def test_alert_maintenance_and_work_order_leaves(
    cli: Cli, capsys: pytest.CaptureFixture[str]
) -> None:
    seed(cli)
    assert (
        cli(
            "smart-plant",
            "rule-add",
            "--code",
            "VIB-HI",
            "--sensor",
            "VIB-1",
            "--name",
            "bearing hot",
            "--comparator",
            "above",
            "--threshold-milli",
            "5000",
            "--sustain-samples",
            "2",
            "--severity",
            "critical",
        )
        == 0
    )
    capsys.readouterr()
    assert cli("smart-plant", "alert-evaluate") == 1  # new alert raised
    assert "created_count=1" in capsys.readouterr().out
    assert cli("smart-plant", "alert-evaluate") == 0  # idempotent
    capsys.readouterr()
    assert cli("smart-plant", "alert-list", "--status", "open") == 0
    out = capsys.readouterr().out
    assert "triggered_at=2027-03-05T00:00:00" in out
    code = next(part.split("=", 1)[1] for part in out.split() if part.startswith("code=AL"))
    assert (
        cli(
            "smart-plant",
            "alert-status",
            code,
            "--status",
            "acknowledged",
            "--at",
            "2027-03-05T01:00:00",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        cli(
            "smart-plant",
            "model-add",
            "--code",
            "VIB-TREND",
            "--machine",
            "D-1",
            "--name",
            "Bearing wear",
            "--kind",
            "trend",
            "--sensor",
            "VIB-1",
            "--threshold-milli",
            "8000",
            "--window-samples",
            "5",
            "--warn-remaining-hours",
            "168",
            "--estimated-cost",
            "450.00",
        )
        == 0
    )
    capsys.readouterr()
    assert cli("smart-plant", "model-list", "--machine", "D-1") == 0
    capsys.readouterr()
    assert cli("smart-plant", "model-show", "VIB-TREND") == 0
    assert "estimated_cost_cents=450.00" in capsys.readouterr().out
    assert cli("smart-plant", "remaining-life", "VIB-TREND") == 1
    assert "remaining_hours=96" in capsys.readouterr().out
    assert (
        cli(
            "smart-plant",
            "assess",
            "--code",
            "ASM-1",
            "--model",
            "VIB-TREND",
            "--assessed-at",
            "2027-03-05T12:00:00",
        )
        == 1
    )
    assert "risk_band=due" in capsys.readouterr().out
    assert (
        cli(
            "smart-plant",
            "work-order-generate",
            "--code",
            "WO-1",
            "--model",
            "VIB-TREND",
            "--due-on",
            "2027-03-08",
        )
        == 0
    )
    assert "priority=high" in capsys.readouterr().out
    assert cli("smart-plant", "work-order-list", "--status", "open") == 0
    capsys.readouterr()
    assert (
        cli(
            "smart-plant",
            "work-order-status",
            "WO-1",
            "--status",
            "completed",
            "--on",
            "2027-03-07",
            "--actual-cost",
            "430.00",
        )
        == 0
    )
    assert "actual_cost_cents=430.00" in capsys.readouterr().out
    assert cli("smart-plant", "rule-list") == 0
    capsys.readouterr()
    assert cli("smart-plant", "rule-status", "VIB-HI", "--status", "disabled") == 0
    capsys.readouterr()
    assert cli("smart-plant", "sensor-status", "VIB-1", "--status", "offline") == 0
    capsys.readouterr()


def test_twin_and_overview_leaves(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    assert cli("smart-plant", "twin-node-list", "--plant", "NORTH") == 0
    assert "IRON" in capsys.readouterr().out
    assert (
        cli("smart-plant", "twin-bottleneck", "--plant", "NORTH", "--demand-pieces-per-hour", "900")
        == 1
    )
    out = capsys.readouterr().out
    assert "bottleneck_node_code=IRON" in out and "shortfall_pph=100" in out
    assert (
        cli(
            "smart-plant",
            "twin-what-if",
            "--plant",
            "NORTH",
            "--demand-pieces-per-hour",
            "900",
            "--add-machines",
            "IRON=1",
        )
        == 0
    )
    assert "throughput_delta_pph=100" in capsys.readouterr().out
    assert (
        cli(
            "smart-plant",
            "twin-snapshot",
            "--code",
            "SNAP-1",
            "--plant",
            "NORTH",
            "--taken-at",
            "2027-03-01T08:00:00",
            "--demand-pieces-per-hour",
            "900",
            "--queues",
            "WASH=240,IRON=400",
        )
        == 1
    )
    assert "lead_time_minutes=77" in capsys.readouterr().out
    assert cli("smart-plant", "twin-snapshot-show", "SNAP-1") == 1
    capsys.readouterr()
    assert (
        cli(
            "smart-plant",
            "twin-node-add",
            "--code",
            "FOLD",
            "--plant",
            "NORTH",
            "--name",
            "Fold",
            "--stage",
            "fold",
            "--sequence",
            "6",
            "--rate-pieces-per-hour",
            "2000",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        cli(
            "smart-plant",
            "twin-link-add",
            "--from-node",
            "PACK",
            "--to-node",
            "FOLD",
            "--transfer-minutes",
            "3",
        )
        == 0
    )
    capsys.readouterr()
    assert cli("smart-plant", "twin-node-status", "FOLD", "--status", "offline") == 0
    capsys.readouterr()
    # Overview: no models/alerts yet, calibration not due -> clean.
    assert cli("smart-plant", "overview", "--as-of", "2027-03-10T00:00:00") == 0
    out = capsys.readouterr().out
    assert "sensor_count=3" in out and "has_issues=False" in out
    # After the calibration due date the overview is the negative answer.
    assert cli("smart-plant", "overview", "--as-of", "2027-06-02T00:00:00") == 1
    capsys.readouterr()
    # Missing actor on a mutation is unusable input.
    assert cli("smart-plant", "sensor-status", "TEMP-1", "--status", "offline", actor=None) == 2
    capsys.readouterr()
