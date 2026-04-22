"""Peak plans: the sets a full house needs, stated in advance.

The weekend a park fills or a hall moves in, the laundry either
has the sets ready or it does not. A peak plan states, for one
property over one window, the expected occupancy in basis
points, the sets each occupied unit needs, and the extra buffer
in basis points; the required sets are then exact ceiling
arithmetic over the property's active units, recomputed on
every read so a unit entering maintenance changes the plan's
answer rather than leaving a stale number standing. Approval
is a second-person act -- the planner never approves their own
buffer -- and two approved or active plans for one property
never overlap, so the peak answer is never two answers.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.records import (
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    require_second_person,
    stamp,
)
from linenloop.stay_common import (
    BPS_WHOLE,
    ceil_div,
    count_rows,
    require_bps,
    require_count,
    require_date_range,
    require_no_overlap,
)
from linenloop.stay_properties import get_property

PEAK_STATUSES = ("draft", "approved", "active", "completed", "cancelled")
_PEAK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "cancelled"),
    "approved": ("active", "cancelled"),
    "active": ("completed",),
    "completed": (),
    "cancelled": (),
}
_PEAK_SELECT = (
    "SELECT x.*, p.code AS property_code, p.kind AS property_kind"
    " FROM stay_peak_plans x JOIN stay_properties p ON p.id = x.property_id"
)


@mutation
def add_peak_plan(
    db: Database,
    actor: str,
    code: str,
    property_code: str,
    name: str,
    starts_on: str,
    ends_on: str,
    expected_occupancy_bps: int,
    sets_per_unit: int = 1,
    extra_sets_bps: int = 0,
) -> Row:
    """Draft a peak plan for a property window."""
    prop = get_property(db, property_code)
    if prop["status"] == "retired":
        raise StateError(f"stay property {property_code} is retired; it takes no plans")
    starts, ends = require_date_range(starts_on, ends_on, "plan starts on", "plan ends on")
    occupancy = require_bps(expected_occupancy_bps, "expected occupancy basis points")
    if occupancy == 0:
        raise ValidationError("expected occupancy must be above zero basis points")
    code = v.require_code(code, "peak plan code")
    create_coded(
        db,
        actor,
        "stay_peak_plans",
        "stay_peak_plan",
        "peak plan",
        {
            "code": code,
            "property_id": int(prop["id"]),
            "name": v.require_text(name, "peak plan name"),
            "starts_on": starts.isoformat(),
            "ends_on": ends.isoformat(),
            "expected_occupancy_bps": occupancy,
            "sets_per_unit": require_count(sets_per_unit, "sets per unit", 1, 20),
            "extra_sets_bps": require_bps(extra_sets_bps, "extra sets basis points"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return peak_plan_detail(db, code)


def get_peak_plan(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _PEAK_SELECT, code, "peak plan")


def peak_plan_detail(db: Database, code: str) -> Row:
    """One plan with its exact required-sets arithmetic shown."""
    plan = get_peak_plan(db, code)
    active_units = count_rows(
        db,
        "SELECT COUNT(*) AS n FROM stay_units WHERE property_id = ? AND status = 'active'",
        (plan["property_id"],),
    )
    expected_units = ceil_div(active_units * int(plan["expected_occupancy_bps"]), BPS_WHOLE)
    base_sets = expected_units * int(plan["sets_per_unit"])
    required_sets = ceil_div(base_sets * (BPS_WHOLE + int(plan["extra_sets_bps"])), BPS_WHOLE)
    return {
        **plan,
        "active_units": active_units,
        "expected_occupied_units": expected_units,
        "base_sets": base_sets,
        "required_sets": required_sets,
        "buffer_sets": required_sets - base_sets,
    }


def list_peak_plans(
    db: Database,
    property_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, PEAK_STATUSES)
    return list_select(
        db,
        _PEAK_SELECT,
        "x.starts_on, x.code",
        limit,
        ("p.code", property_code or None),
        ("x.status", cleaned),
    )


@mutation
def set_peak_status(db: Database, actor: str, code: str, status: str, on: str = "") -> Row:
    """Approve (second person), activate, complete or cancel."""
    plan = get_peak_plan(db, code)
    target = status.strip().lower()
    extra: dict[str, object] = {}
    if target == "approved":
        require_second_person(actor, str(plan["created_by"]), f"approving peak plan {code}")
        if not on:
            raise ValidationError("approving a peak plan needs an --on date")
        detail = peak_plan_detail(db, code)
        if int(detail["active_units"]) == 0:
            raise StateError(
                f"peak plan {code} covers a property with no active units;"
                " there is no peak to plan for"
            )
        require_no_overlap(
            db,
            "SELECT code FROM stay_peak_plans WHERE property_id = ? AND id <> ?"
            " AND status IN ('approved', 'active')"
            " AND starts_on <= ? AND ? <= ends_on ORDER BY code LIMIT 1",
            (plan["property_id"], plan["id"], plan["ends_on"], plan["starts_on"]),
            f"peak plan {code} overlaps an approved plan",
        )
        extra = {
            "approved_by": actor,
            "approved_on": v.parse_date(on, "approved on").isoformat(),
        }
    move_status(
        db,
        actor,
        "stay_peak_plans",
        "stay_peak_plan",
        "peak plan",
        plan,
        status,
        _PEAK_TRANSITIONS,
        extra=extra,
    )
    return peak_plan_detail(db, code)
