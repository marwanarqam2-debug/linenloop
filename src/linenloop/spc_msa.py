"""Gauge R&R studies: crossed ANOVA variance components, exactly.

Before a chart or capability index means anything, the gauge
must be shown to discriminate: the same parts measured
repeatedly by several operators. This is the crossed design
(parts x operators x trials, balanced) analysed by ANOVA sums
of squares kept as exact fractions, giving variance components
for repeatability (equipment variation), reproducibility
(operator and operator-by-part interaction), part-to-part
variation and the total. Stored sigmas are milli-units rounded
once; the headline percentage -- gauge R&R as a share of study
variation, and of tolerance when one is stated -- is basis
points rounded by integer comparison of squares. The number of
distinct categories follows the AIAG convention,
``floor(1.41 * sigma_part / sigma_grr)``, computed exactly.

Verdict bands are the AIAG ones: under 10% of study variation
acceptable, 10-30% marginal (conditional on the application),
over 30% unacceptable; when a tolerance is stated the worse of
the study and tolerance bands decides. Approval is a second
person, and the calibration certificate that later links to
this study must name the same gauge.
"""

from __future__ import annotations

from fractions import Fraction
from typing import cast

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import create_coded, fetch_coded_row, list_select, move_status
from linenloop.spc_common import (
    floor_scaled_sqrt,
    insert_child_row,
    require_count,
    require_milli,
    require_second_person,
    round_scaled_sqrt,
    stamp,
)
from linenloop.spc_gauges import require_usable_gauge

MSA_STATUSES = ("collecting", "analysed", "approved")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "collecting": ("analysed",),
    "analysed": ("approved",),
    "approved": (),
}

_SELECT = (
    "SELECT x.*, g.code AS gauge_code FROM spc_msa_studies x JOIN spc_gauges g ON g.id = x.gauge_id"
)


def verdict_for(grr_bps: int, grr_tolerance_bps: int, has_tolerance: bool) -> str:
    """AIAG bands; the worse of study/tolerance shares decides."""
    worst = max(grr_bps, grr_tolerance_bps if has_tolerance else 0)
    if worst < 1000:
        return "acceptable"
    if worst <= 3000:
        return "marginal"
    return "unacceptable"


def variance_components(
    cells: dict[tuple[int, str], list[int]],
) -> dict[str, Fraction | int]:
    """ANOVA variance components of a balanced crossed design.

    ``cells`` maps ``(part_no, operator_code)`` to its trial
    readings. Returns exact variance fractions plus the design
    dimensions; negative components are floored at zero, the
    standard convention, since a variance cannot be negative
    and the estimate is sampling noise around none.
    """
    parts = sorted({part for part, _op in cells})
    operators = sorted({op for _part, op in cells})
    if len(parts) < 2 or len(operators) < 2:
        raise ValidationError("gauge R&R needs at least two parts and two operators")
    trials = {len(values) for values in cells.values()}
    if len(cells) != len(parts) * len(operators) or len(trials) != 1:
        raise ValidationError(
            "gauge R&R needs a balanced design: every operator measures"
            " every part the same number of times"
        )
    r = trials.pop()
    if r < 2:
        raise ValidationError("gauge R&R needs at least two trials per part and operator")
    p, o = len(parts), len(operators)
    flat = [value for values in cells.values() for value in values]
    total = sum(flat)
    correction = Fraction(total * total, len(flat))
    ss_total = sum(value * value for value in flat) - correction
    part_totals = {part: sum(sum(cells[(part, op)]) for op in operators) for part in parts}
    op_totals = {op: sum(sum(cells[(part, op)]) for part in parts) for op in operators}
    ss_part = sum(Fraction(t * t, o * r) for t in part_totals.values()) - correction
    ss_op = sum(Fraction(t * t, p * r) for t in op_totals.values()) - correction
    ss_cells = sum(Fraction(sum(values) ** 2, r) for values in cells.values()) - correction
    ss_inter = ss_cells - ss_part - ss_op
    ss_error = ss_total - ss_cells
    ms_part = ss_part / (p - 1)
    ms_op = ss_op / (o - 1)
    ms_inter = ss_inter / ((p - 1) * (o - 1))
    ms_error = ss_error / (p * o * (r - 1))
    var_error = ms_error
    var_inter = max(Fraction(0), (ms_inter - ms_error) / r)
    var_op = max(Fraction(0), (ms_op - ms_inter) / (p * r))
    var_part = max(Fraction(0), (ms_part - ms_inter) / (o * r))
    return {
        "part_count": p,
        "operator_count": o,
        "trial_count": r,
        "var_ev": var_error,
        "var_av": var_op + var_inter,
        "var_grr": var_error + var_op + var_inter,
        "var_pv": var_part,
        "var_tv": var_error + var_op + var_inter + var_part,
    }


@mutation
def add_msa_study(
    db: Database,
    actor: str,
    code: str,
    name: str,
    gauge_code: str,
    characteristic: str,
    studied_on: str,
    tolerance_milli: int = 0,
) -> Row:
    code = v.require_code(code, "MSA study code")
    day = v.parse_date(studied_on, "studied on").isoformat()
    gauge = require_usable_gauge(db, gauge_code)
    create_coded(
        db,
        actor,
        "spc_msa_studies",
        "spc_msa_study",
        "gauge R&R study",
        {
            "code": code,
            "name": v.require_text(name, "study name"),
            "gauge_id": int(gauge["id"]),
            "characteristic": v.require_text(characteristic, "characteristic"),
            "tolerance_milli": require_milli(tolerance_milli, "tolerance milli", 0),
            "studied_on": day,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_msa_study(db, code)


def get_msa_study(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "gauge R&R study")


def list_msa_studies(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, MSA_STATUSES)
    return list_select(db, _SELECT, "x.studied_on, x.code", limit, ("x.status", cleaned))


@mutation
def add_msa_readings(
    db: Database,
    actor: str,
    code: str,
    readings: list[tuple[int, str, int, int]],
) -> Row:
    """Add ``(part_no, operator_code, trial_no, value_milli)`` rows."""
    study = get_msa_study(db, code)
    if study["status"] != "collecting":
        raise StateError(f"MSA study {code} is {study['status']}; readings are closed")
    if not readings:
        raise ValidationError("at least one reading is required")
    for part_no, operator, trial_no, value in readings:
        part = require_count(part_no, "part number", 1, 10000)
        trial = require_count(trial_no, "trial number", 1, 100)
        operator_code = v.require_code(operator, "operator code")
        existing = db.query_one(
            "SELECT id FROM spc_msa_readings WHERE study_id = ? AND part_no = ?"
            " AND operator_code = ? AND trial_no = ?",
            (study["id"], part, operator_code, trial),
        )
        if existing:
            raise ConflictError(
                f"MSA study {code} already has part {part} operator {operator_code} trial {trial}"
            )
        insert_child_row(
            db,
            "spc_msa_readings",
            {
                "study_id": int(study["id"]),
                "part_no": part,
                "operator_code": operator_code,
                "trial_no": trial,
                "value_milli": require_milli(value, "reading milli"),
            },
        )
    return get_msa_study(db, code)


@mutation
def analyse_msa(db: Database, actor: str, code: str, on: str) -> Row:
    """Compute variance components and the verdict; closes readings."""
    day = v.parse_date(on, "analysed on").isoformat()
    study = get_msa_study(db, code)
    if study["status"] != "collecting":
        raise StateError(f"MSA study {code} is {study['status']}; it cannot be re-analysed")
    rows = db.query(
        "SELECT part_no, operator_code, value_milli FROM spc_msa_readings"
        " WHERE study_id = ? ORDER BY part_no, operator_code, trial_no",
        (study["id"],),
    )
    cells: dict[tuple[int, str], list[int]] = {}
    for row in rows:
        key = (int(row["part_no"]), str(row["operator_code"]))
        cells.setdefault(key, []).append(int(row["value_milli"]))
    components = variance_components(cells)
    var_grr = cast(Fraction, components["var_grr"])
    var_tv = cast(Fraction, components["var_tv"])
    var_pv = cast(Fraction, components["var_pv"])
    if var_tv == 0:
        raise StateError(f"MSA study {code} readings show no variation at all")
    tolerance = int(study["tolerance_milli"])
    grr_bps = round_scaled_sqrt(Fraction(10000), var_grr / var_tv)
    grr_tolerance_bps = round_scaled_sqrt(Fraction(60000, tolerance), var_grr) if tolerance else 0
    ndc = 99 if var_grr == 0 else min(99, floor_scaled_sqrt(Fraction(141, 100), var_pv / var_grr))
    db.execute(
        "UPDATE spc_msa_studies SET part_count = ?, operator_count = ?,"
        " trial_count = ?, ev_milli = ?, av_milli = ?, grr_milli = ?,"
        " pv_milli = ?, tv_milli = ?, grr_bps = ?, grr_tolerance_bps = ?,"
        " ndc = ?, verdict = ? WHERE id = ?",
        (
            components["part_count"],
            components["operator_count"],
            components["trial_count"],
            round_scaled_sqrt(Fraction(1), cast(Fraction, components["var_ev"])),
            round_scaled_sqrt(Fraction(1), cast(Fraction, components["var_av"])),
            round_scaled_sqrt(Fraction(1), var_grr),
            round_scaled_sqrt(Fraction(1), var_pv),
            round_scaled_sqrt(Fraction(1), var_tv),
            grr_bps,
            grr_tolerance_bps,
            ndc,
            verdict_for(grr_bps, grr_tolerance_bps, bool(tolerance)),
            study["id"],
        ),
    )
    fresh = get_msa_study(db, code)
    move_status(
        db,
        actor,
        "spc_msa_studies",
        "spc_msa_study",
        "gauge R&R study",
        fresh,
        "analysed",
        _TRANSITIONS,
        extra={"analysed_by": actor, "analysed_on": day},
    )
    return get_msa_study(db, code)


@mutation
def approve_msa(db: Database, actor: str, code: str, on: str) -> Row:
    """Approve an analysed study; never its analyst."""
    day = v.parse_date(on, "approved on").isoformat()
    study = get_msa_study(db, code)
    require_second_person(actor, str(study["analysed_by"]), f"MSA study {code} approval")
    move_status(
        db,
        actor,
        "spc_msa_studies",
        "spc_msa_study",
        "gauge R&R study",
        study,
        "approved",
        _TRANSITIONS,
        extra={"approved_by": actor, "approved_on": day},
    )
    return get_msa_study(db, code)
