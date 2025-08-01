"""Smart-plant command group: sensors, telemetry ingestion, rollups.

Values are integer milli-units of each sensor kind's canonical unit
(``--value-milli 72500`` is 72.5 degC); floats are refused so no
binary rounding decides a threshold. Timestamps are naive local
``YYYY-MM-DDTHH:MM:SS``. Exit 1 is the negative answer: calibration
overdue, an import with row failures, a series with gaps. Alert,
maintenance, twin and overview leaves live in
:mod:`linenloop.cli.smart_plant_ops`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    smartplant_calibrations,
    smartplant_ingest,
    smartplant_rollups,
    smartplant_sensors,
)
from linenloop.cli import common as c
from linenloop.cli import smart_plant_ops
from linenloop.cli.common import call_handler

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

cal, ing, rol, sen = (
    smartplant_calibrations,
    smartplant_ingest,
    smartplant_rollups,
    smartplant_sensors,
)


def register(groups: SubParsers) -> None:
    group = c.add_group(
        groups,
        "smart-plant",
        "smart plant: sensors, telemetry, rollups, alerts, predictive maintenance, twin",
    )
    c.register_table(
        group,
        {
            "sensor-add": (
                "register a sensor against a plant (and usually a machine)",
                call_handler(
                    sen.add_sensor,
                    "code",
                    "plant",
                    "name",
                    "kind",
                    "min_value_milli",
                    "max_value_milli",
                    "machine",
                    "location",
                    "sample_interval_seconds",
                    "calibration_offset_milli",
                    "calibration_gain_bps",
                    "calibration_due_on",
                    "installed_on",
                    actor=True,
                ),
                c.spec(
                    "code! plant! name! kind! min-value-milli:int! max-value-milli:int!",
                    "machine:default= location:default= sample-interval-seconds:int=60",
                    "calibration-offset-milli:int=0 calibration-gain-bps:int=10000",
                    "calibration-due-on:default= installed-on:default=",
                ),
            ),
            "sensor-list": (
                "registered sensors",
                call_handler(sen.list_sensors, "plant", "kind", "status", "limit"),
                c.spec("plant kind status @limit"),
            ),
            "sensor-show": (
                "one sensor",
                call_handler(sen.get_sensor, "code"),
                c.spec("=code"),
            ),
            "sensor-status": (
                "degrade, take offline, restore or retire a sensor",
                call_handler(sen.set_sensor_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "calibration-record": (
                "calibrate a sensor against a reference value",
                call_handler(
                    cal.record_calibration,
                    "sensor",
                    "on",
                    "reference_milli",
                    "observed_milli",
                    "tolerance_milli",
                    "interval_days",
                    "note",
                    actor=True,
                ),
                c.spec(
                    "sensor! on! reference-milli:int! observed-milli:int!",
                    "tolerance-milli:int! interval-days:int=180 note:default=",
                ),
            ),
            "calibration-list": (
                "calibration history for one sensor",
                call_handler(cal.list_calibrations, "sensor", "limit"),
                c.spec("sensor! @limit"),
            ),
            "calibration-due": (
                "sensors due calibration (exit 1 if any overdue)",
                call_handler(cal.calibration_due, "as_of", "limit", negative_key="has_overdue"),
                c.spec("as-of! @limit"),
            ),
            "import-file": (
                "import a CSV/JSON telemetry file (exit 1 on row failures)",
                call_handler(
                    ing.import_file,
                    "code",
                    "path",
                    "format",
                    "source_name",
                    actor=True,
                    negative_key="has_failures",
                ),
                c.spec("code! path! format:default= source-name:default="),
            ),
            "import-show": (
                "one telemetry import batch",
                call_handler(ing.get_import, "code"),
                c.spec("=code"),
            ),
            "import-failures": (
                "typed per-row failures of an import batch",
                call_handler(ing.list_import_failures, "code", "limit"),
                c.spec("=code @limit"),
            ),
            "reading-add": (
                "record one reading by hand (raw milli-units)",
                call_handler(
                    ing.add_reading,
                    "sensor",
                    "observed_at",
                    "value_milli",
                    "quality",
                    actor=True,
                ),
                c.spec("sensor! observed-at! value-milli:int! quality:default=good"),
            ),
            "reading-list": (
                "readings for one sensor in time order",
                call_handler(ing.list_readings, "sensor", "quality", "limit"),
                c.spec("sensor! quality @limit"),
            ),
            "rollup-build": (
                "rebuild hour/day rollup buckets for a sensor window",
                call_handler(
                    rol.build_rollups,
                    "sensor",
                    "bucket_kind",
                    "starts_at",
                    "ends_at",
                    actor=True,
                ),
                c.spec("sensor! bucket-kind! starts-at! ends-at!"),
            ),
            "rollup-list": (
                "rollup buckets for one sensor",
                call_handler(rol.list_rollups, "sensor", "bucket_kind", "limit"),
                c.spec("sensor! bucket-kind @limit"),
            ),
            "series-stats": (
                "exact window statistics and gaps (exit 1 if gaps)",
                call_handler(
                    rol.series_stats,
                    "sensor",
                    "starts_at",
                    "ends_at",
                    negative_key="has_gaps",
                ),
                c.spec("sensor! starts-at! ends-at!"),
            ),
        },
    )
    smart_plant_ops.register_ops(group)
