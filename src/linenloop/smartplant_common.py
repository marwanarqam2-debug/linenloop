"""Shared arithmetic and plumbing for the smart plant.

Every measured quantity is an integer count of milli-units of the
sensor kind's canonical unit (72.5 degC is 72500 milli-degC, a
vibration of 4.25 mm/s is 4250). Floats and bools are refused at
every boundary, exactly as money is refused elsewhere: a gateway
that sends 72.5 must send 72500, so no binary float ever decides
whether a threshold was crossed. Money (work-order costs) is integer
USD cents. Ratios are basis points; the one rounding rule is the
house rule (half away from zero, once, at the final division) via
:mod:`linenloop.arithmetic`.

Telemetry timestamps are naive local ``YYYY-MM-DDTHH:MM:SS`` moments:
the plant clock is the clock the gateway stamped, and ordering,
dedupe and bucketing all compare against that same clock. Seconds
are required (unlike event schedules) because sensors sample inside
a minute; offsets are refused rather than silently converted.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from linenloop import validation as v
from linenloop.arithmetic import BPS_WHOLE, ceil_div, ratio_bps, round_div
from linenloop.errors import ValidationError
from linenloop.records import audit_row as audit
from linenloop.records import child_inserter, stamp
from linenloop.records import create_coded as create_row
from linenloop.records import fetch_coded_row as get_row
from linenloop.records import list_select as list_rows

__all__ = [
    "ALERT_STATUSES",
    "BUCKET_KINDS",
    "CHILD_TABLES",
    "COMPARATORS",
    "KIND_SPECS",
    "MODEL_KINDS",
    "PRIORITIES",
    "QUALITIES",
    "RISK_BANDS",
    "SENSOR_KINDS",
    "SENSOR_STATUSES",
    "SEVERITIES",
    "STAGES",
    "WORK_ORDER_STATUSES",
    "audit",
    "calibrated",
    "ceil_div",
    "create_row",
    "get_row",
    "insert_child_row",
    "list_rows",
    "moment_text",
    "parse_moment",
    "ratio_bps",
    "require_cents",
    "require_count",
    "require_milli",
    "round_div",
    "stamp",
]

# kind -> (canonical unit, hard minimum milli, hard maximum milli).
# The hard range is physics, not policy: a humidity above 100% or a
# pH above 14 is a broken sensor or a broken file, never data. The
# operator's plausible range on the sensor row may only narrow it.
KIND_SPECS: dict[str, tuple[str, int, int]] = {
    "temperature_c": ("deg_c", -50_000, 300_000),
    "vibration_mm_s": ("mm_s", 0, 100_000),
    "pressure_kpa": ("kpa", 0, 2_000_000),
    "humidity_pct": ("pct", 0, 100_000),
    "current_a": ("amp", 0, 1_000_000),
    "flow_l_min": ("l_min", 0, 10_000_000),
    "ph": ("ph", 0, 14_000),
    "concentration_ppm": ("ppm", 0, 1_000_000_000),
    "run_hours": ("hours", 0, 1_000_000_000),
}
SENSOR_KINDS = tuple(KIND_SPECS)
SENSOR_STATUSES = ("active", "degraded", "offline", "retired")
QUALITIES = ("good", "suspect")
BUCKET_KINDS = ("hour", "day")
COMPARATORS = ("above", "below")
SEVERITIES = ("warning", "critical")
ALERT_STATUSES = ("open", "acknowledged", "resolved")
MODEL_KINDS = ("threshold", "trend", "run_hours")
RISK_BANDS = ("ok", "watch", "due", "overdue")
PRIORITIES = ("low", "normal", "high", "critical")
WORK_ORDER_STATUSES = ("open", "in_progress", "completed", "cancelled")
STAGES = (
    "intake",
    "sort",
    "wash",
    "extract",
    "dry",
    "iron",
    "fold",
    "pack",
    "dispatch",
)

CHILD_TABLES = frozenset(
    {
        "smartplant_calibrations",
        "smartplant_readings",
        "smartplant_import_failures",
        "smartplant_rollups",
        "smartplant_twin_links",
        "smartplant_twin_snapshot_lines",
    }
)

MAX_CENTS = 10**15
MAX_COUNT = 10_000_000
require_cents = v.cents_checker(MAX_CENTS)
require_count = v.count_checker(0, MAX_COUNT)
insert_child_row = child_inserter(CHILD_TABLES)
MAX_MILLI = 10**12
_MOMENT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$")


def require_milli(value: int, field: str) -> int:
    """An integer milli-unit measurement; floats/bools refused, not coerced."""
    return v.require_strict_int(
        value, field, -MAX_MILLI, MAX_MILLI, noun="whole number of milli-units"
    )


def parse_moment(value: str, field: str) -> datetime:
    """A naive local ``YYYY-MM-DDTHH:MM:SS`` moment, refused loudly otherwise."""
    text = value.strip() if isinstance(value, str) else ""
    if not _MOMENT_RE.match(text):
        raise ValidationError(f"{field} must be YYYY-MM-DDTHH:MM:SS: {value!r}")
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        raise ValidationError(f"{field} is not a real moment: {value!r}") from None


def moment_text(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S")


def add_seconds(moment: datetime, seconds: int) -> datetime:
    return moment + timedelta(seconds=seconds)


def calibrated(raw_milli: int, gain_bps: int, offset_milli: int) -> int:
    """Linear calibration: ``round(raw * gain_bps / 10000) + offset``, once."""
    return round_div(raw_milli * gain_bps, BPS_WHOLE) + offset_milli
