"""Process capability studies: Cp, Cpk, Pp, Ppk in exact arithmetic.

A capability index is a ratio involving a square root, which is
exactly where float pipelines start disagreeing with themselves.
Here the mean and both variances (within-subgroup pooled, and
overall) are exact fractions, and each index is rounded once to
milli-index units by integer comparison of squares
(:func:`linenloop.spc_common.round_scaled_sqrt`). Cp/Cpk use the
within sigma -- what the process could do if only common-cause
variation remained -- while Pp/Ppk use the overall sigma, what
it actually did over the study window. The gap between them is
the long-term drift, stated in the same units.

A study is recorded from raw subgrouped readings or lifted from
a chart's subgroups in a period; either way the readings travel
with the study, so the indices can be recomputed and audited.
Approval is a second-person act. Verdict bands follow the usual
convention: Cpk at least 1.330 capable, at least 1.000 marginal,
below that not capable.
"""

from __future__ import annotations

from fractions import Fraction

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.records import create_coded, fetch_coded_row, list_select, move_status
from linenloop.spc_charts import get_chart
from linenloop.spc_common import (
    insert_child_row,
    mean_frac,
    pooled_var_frac,
    process_code,
    require_milli,
    require_second_person,
    round_div,
    round_fraction,
    round_scaled_sqrt,
    sample_var_frac,
    stamp,
)

CAPABILITY_STATUSES = ("recorded", "approved", "superseded")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("approved", "superseded"),
    "approved": ("superseded",),
    "superseded": (),
}
CAPABLE_MILLI = 1330
MARGINAL_MILLI = 1000

_SELECT = (
    "SELECT x.*, c.code AS chart_code FROM spc_capability_studies x"
    " LEFT JOIN spc_charts c ON c.id = x.chart_id"
)


def verdict_for(cpk_milli: int) -> str:
    if cpk_milli >= CAPABLE_MILLI:
        return "capable"
    if cpk_milli >= MARGINAL_MILLI:
        return "marginal"
    return "not_capable"


def capability_indices(
    groups: list[list[int]], lsl_milli: int, usl_milli: int
) -> dict[str, int | str]:
    """Every stored index for one study, computed exactly.

    Pure function of the readings and the specification, so the
    health checks and the tests can recompute what storage holds.
    """
    flat = [value for group in groups for value in group]
    if len(flat) < 2:
        raise ValidationError("a capability study needs at least two readings")
    mean = mean_frac(flat)
    overall_var = sample_var_frac(flat)
    within_var = pooled_var_frac(groups) if any(len(g) >= 2 for g in groups) else overall_var
    if overall_var == 0 or within_var == 0:
        raise ValidationError("capability is undefined for constant readings (zero sigma)")
    width = usl_milli - lsl_milli

    def index(numerator: Fraction, variance: Fraction) -> int:
        # numerator / (3*sigma) in milli-index units, exactly.
        return round_scaled_sqrt(Fraction(1000) * numerator / 3, 1 / variance)

    cp = round_scaled_sqrt(Fraction(1000 * width, 6), 1 / within_var)
    cpu = index(Fraction(usl_milli) - mean, within_var)
    cpl = index(mean - lsl_milli, within_var)
    pp = round_scaled_sqrt(Fraction(1000 * width, 6), 1 / overall_var)
    ppu = index(Fraction(usl_milli) - mean, overall_var)
    ppl = index(mean - lsl_milli, overall_var)
    beyond = sum(1 for value in flat if value < lsl_milli or value > usl_milli)
    return {
        "sample_count": len(flat),
        "subgroup_count": len(groups),
        "mean_milli": round_fraction(mean),
        "sigma_within_milli": round_scaled_sqrt(Fraction(1), within_var),
        "sigma_overall_milli": round_scaled_sqrt(Fraction(1), overall_var),
        "cp_milli": cp,
        "cpu_milli": cpu,
        "cpl_milli": cpl,
        "cpk_milli": min(cpu, cpl),
        "pp_milli": pp,
        "ppk_milli": min(ppu, ppl),
        "observed_ppm": round_div(beyond * 1_000_000, len(flat)),
        "verdict": verdict_for(min(cpu, cpl)),
    }


def _record(
    db: Database,
    actor: str,
    code: str,
    name: str,
    process: str,
    chart_id: int | None,
    lsl_milli: int,
    usl_milli: int,
    studied_on: str,
    groups: list[list[int]],
) -> Row:
    indices = capability_indices(groups, lsl_milli, usl_milli)
    study_id = create_coded(
        db,
        actor,
        "spc_capability_studies",
        "spc_capability_study",
        "capability study",
        {
            "code": code,
            "name": v.require_text(name, "study name"),
            "chart_id": chart_id,
            "process_code": process,
            "lsl_milli": lsl_milli,
            "usl_milli": usl_milli,
            **indices,
            "studied_on": studied_on,
            "studied_by": actor,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    for subgroup_no, group in enumerate(groups, start=1):
        for position, value in enumerate(group, start=1):
            insert_child_row(
                db,
                "spc_capability_readings",
                {
                    "study_id": study_id,
                    "subgroup_no": subgroup_no,
                    "position": position,
                    "value_milli": value,
                },
            )
    return get_study(db, code)


def _checked_spec(lsl_milli: int, usl_milli: int) -> tuple[int, int]:
    lsl = require_milli(lsl_milli, "LSL milli")
    usl = require_milli(usl_milli, "USL milli")
    if usl <= lsl:
        raise ValidationError(f"USL {usl} milli must exceed LSL {lsl} milli")
    return lsl, usl


@mutation
def add_capability(
    db: Database,
    actor: str,
    code: str,
    name: str,
    process: str,
    lsl_milli: int,
    usl_milli: int,
    studied_on: str,
    groups: list[list[int]],
) -> Row:
    """Record a study from subgrouped readings supplied directly."""
    code = v.require_code(code, "capability study code")
    lsl, usl = _checked_spec(lsl_milli, usl_milli)
    day = v.parse_date(studied_on, "studied on").isoformat()
    cleaned = [[require_milli(value, "reading milli") for value in group] for group in groups]
    if not cleaned or any(not group for group in cleaned):
        raise ValidationError("a capability study needs non-empty subgroups of readings")
    return _record(db, actor, code, name, process_code(process), None, lsl, usl, day, cleaned)


@mutation
def add_capability_from_chart(
    db: Database,
    actor: str,
    code: str,
    name: str,
    chart_code: str,
    period_start: str,
    period_end: str,
    studied_on: str,
) -> Row:
    """Record a study from a chart's subgroups inside a period.

    The specification comes from the chart; a chart without one
    cannot answer a capability question and refuses loudly.
    """
    code = v.require_code(code, "capability study code")
    start, end = v.parse_period(period_start, period_end)
    day = v.parse_date(studied_on, "studied on").isoformat()
    chart = get_chart(db, chart_code)
    if chart["chart_kind"] != "variables":
        raise ValidationError(f"chart {chart_code} is a p-chart; capability needs readings")
    if not int(chart["has_spec"]):
        raise StateError(f"chart {chart_code} carries no specification limits")
    subgroups = db.query(
        "SELECT id FROM spc_subgroups WHERE chart_id = ?"
        " AND taken_on >= ? AND taken_on <= ? ORDER BY seq",
        (chart["id"], start.isoformat(), end.isoformat()),
    )
    if not subgroups:
        raise StateError(f"chart {chart_code} has no subgroups between {start} and {end}")
    groups: list[list[int]] = []
    for subgroup in subgroups:
        rows = db.query(
            "SELECT value_milli FROM spc_subgroup_readings WHERE subgroup_id = ? ORDER BY position",
            (subgroup["id"],),
        )
        groups.append([int(row["value_milli"]) for row in rows])
    return _record(
        db,
        actor,
        code,
        name,
        str(chart["process_code"]),
        int(chart["id"]),
        int(chart["lsl_milli"]),
        int(chart["usl_milli"]),
        day,
        groups,
    )


def get_study(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "capability study")


def list_studies(
    db: Database,
    process: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, CAPABILITY_STATUSES)
    return list_select(
        db,
        _SELECT,
        "x.studied_on, x.code",
        limit,
        ("x.process_code", process or None),
        ("x.status", cleaned),
    )


@mutation
def approve_study(db: Database, actor: str, code: str, on: str) -> Row:
    """Approve a recorded study; never its own author."""
    day = v.parse_date(on, "approved on").isoformat()
    study = get_study(db, code)
    require_second_person(actor, str(study["studied_by"]), f"capability study {code} approval")
    move_status(
        db,
        actor,
        "spc_capability_studies",
        "spc_capability_study",
        "capability study",
        study,
        "approved",
        _TRANSITIONS,
        extra={"approved_by": actor, "approved_on": day},
    )
    return get_study(db, code)
