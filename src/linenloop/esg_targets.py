"""Science-based targets: base year, pathway, progress, required rate.

A target states its scope set, base year, target year, reduction
in basis points against the base and its pathway (linear or
compound). The base-year figure is either computed from the
recorded inventory for that year -- refusing if unfactored or
uncategorised emissions would silently shrink the base -- or
supplied explicitly with its source named; there is no default
base. Progress for a year is recorded the same way (computed from
records, or explicit with a source) and judged against the exact
rational path value for that year. The required annual reduction
is stated both ways: linear milli-grams per year as an exact
fraction, and the smallest whole-basis-point compound rate whose
path reaches the target.
"""

from __future__ import annotations

from fractions import Fraction
from typing import Any

from linenloop import validation as v
from linenloop.arithmetic import BPS_WHOLE, round_div
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.esg_common import (
    audit,
    compound_rate_bps,
    create_row,
    get_row,
    insert_child,
    list_rows,
    parse_scopes,
    path_value,
    ratio_bps,
    require_grams_milli,
    require_year,
    scopes_text,
    stamp,
)
from linenloop.esg_inventory import compute_inventory
from linenloop.records import check_transition, record_status_change

_SELECT = "SELECT x.* FROM esg_targets x"
STATUSES = ("active", "retired")
PATHWAYS = ("linear", "compound")
_TRANSITIONS = {"active": ("retired",), "retired": ()}


def _shape(row: Row) -> Row:
    row["scopes"] = [int(part) for part in str(row["included_scopes"]).split(",")]
    return row


def get_target(db: Database, code: str) -> Row:
    return _shape(get_row(db, _SELECT, code, "ESG target"))


def list_targets(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, STATUSES)
    return [_shape(row) for row in list_rows(db, _SELECT, "x.code", limit, ("x.status", cleaned))]


def _computed_year(db: Database, year: int, scopes: tuple[int, ...], plant_code: str) -> int:
    inventory = compute_inventory(db, f"{year}-01-01", f"{year}-12-31", plant_code, scopes)
    if inventory["unfactored_kinds"] or int(inventory["uncategorised_grams_milli"]) > 0:
        raise ConflictError(
            f"{year} inventory is incomplete (unfactored "
            f"{inventory['unfactored_kinds']}, uncategorised "
            f"{inventory['uncategorised_grams_milli']} milli-grams); "
            "supply the figure explicitly with its source instead"
        )
    if int(inventory["batches"]) == 0:
        raise ConflictError(f"no finished batches recorded in {year}; nothing to compute from")
    return int(inventory["total_grams_milli"])


@mutation
def add_target(
    db: Database,
    actor: str,
    code: str,
    name: str,
    scopes: str,
    base_year: int,
    base_grams_milli: int | None,
    base_source: str,
    target_year: int,
    reduction_bps: int,
    pathway: str,
    plant_code: str,
) -> Row:
    """Create a target; base figure computed or explicit, never defaulted."""
    code = v.require_code(code, "target code")
    parsed = parse_scopes(scopes)
    base_year = require_year(base_year, "base year")
    target_year = require_year(target_year, "target year")
    if target_year <= base_year:
        raise ValidationError("target year must be after base year")
    v.require_int(reduction_bps, "reduction basis points", 1, BPS_WHOLE)
    pathway = v.require_choice(pathway, PATHWAYS, "pathway")
    base_source = v.require_text(base_source, "base source", 1000)
    if base_grams_milli is None:
        base = _computed_year(db, base_year, parsed, plant_code)
    else:
        base = require_grams_milli(base_grams_milli, "base emissions", minimum=1)
    target = round_div(base * (BPS_WHOLE - reduction_bps), BPS_WHOLE)
    create_row(
        db,
        actor,
        "esg_targets",
        "esg_target",
        "ESG target",
        {
            "code": code,
            "name": v.require_text(name, "name"),
            "included_scopes": scopes_text(parsed),
            "base_year": base_year,
            "base_grams_milli": base,
            "base_source": base_source,
            "target_year": target_year,
            "reduction_bps": reduction_bps,
            "target_grams_milli": target,
            "pathway": pathway,
            "status": "active",
            "actor": actor,
            "created_at": stamp(),
        },
        {"code": code, "base_year": base_year, "target_year": target_year},
    )
    return get_target(db, code)


@mutation
def retire_target(db: Database, actor: str, code: str) -> Row:
    row = get_target(db, code)
    check_transition(str(row["status"]), "retired", _TRANSITIONS, "ESG target", code)
    record_status_change(db, actor, "esg_targets", "esg_target", code, row, "retired")
    return get_target(db, code)


def target_path(db: Database, code: str) -> dict[str, Any]:
    target = get_target(db, code)
    years = [
        {
            "year": year,
            "path_grams_milli": path_value(
                int(target["base_grams_milli"]),
                int(target["target_grams_milli"]),
                int(target["base_year"]),
                int(target["target_year"]),
                year,
                str(target["pathway"]),
            ),
        }
        for year in range(int(target["base_year"]), int(target["target_year"]) + 1)
    ]
    return {"code": code, "pathway": target["pathway"], "years": years}


def required_reduction(db: Database, code: str) -> dict[str, Any]:
    target = get_target(db, code)
    base, goal = int(target["base_grams_milli"]), int(target["target_grams_milli"])
    years = int(target["target_year"]) - int(target["base_year"])
    linear = Fraction(base - goal, years)
    return {
        "code": code,
        "years": years,
        "base_grams_milli": base,
        "target_grams_milli": goal,
        "linear_grams_milli_per_year_numerator": linear.numerator,
        "linear_grams_milli_per_year_denominator": linear.denominator,
        "linear_grams_milli_per_year_rounded": round_div(linear.numerator, linear.denominator),
        "compound_rate_bps": compound_rate_bps(base, goal, years),
    }


@mutation
def record_progress(
    db: Database,
    actor: str,
    code: str,
    year: int,
    actual_grams_milli: int | None,
    source: str,
    plant_code: str,
) -> dict[str, Any]:
    """Record one year's actual against a target, computed or explicit."""
    target = get_target(db, code)
    if target["status"] != "active":
        raise StateError(f"ESG target {code} is retired")
    year = require_year(year)
    if not int(target["base_year"]) <= year <= int(target["target_year"]):
        raise ValidationError(
            f"progress year {year} is outside {target['base_year']}..{target['target_year']}"
        )
    source = v.require_text(source, "progress source", 1000)
    if actual_grams_milli is None:
        actual = _computed_year(db, year, parse_scopes(str(target["included_scopes"])), plant_code)
    else:
        actual = require_grams_milli(actual_grams_milli, "actual emissions", minimum=0)
    existing = db.query_one(
        "SELECT id FROM esg_target_progress WHERE target_id = ? AND year = ?",
        (target["id"], year),
    )
    if existing:
        raise ConflictError(f"ESG target {code} already has progress for {year}")
    row_id = insert_child(
        db,
        "esg_target_progress",
        {
            "target_id": int(target["id"]),
            "year": year,
            "actual_grams_milli": actual,
            "source": source,
            "actor": actor,
            "created_at": stamp(),
        },
    )
    audit(
        db,
        actor,
        "esg_target.progress",
        "esg_target",
        int(target["id"]),
        {
            "code": code,
            "year": year,
            "actual_grams_milli": actual,
            "progress_id": row_id,
        },
    )
    return progress_report(db, code)


def progress_report(db: Database, code: str) -> dict[str, Any]:
    """Recorded actuals judged against the path, year by year."""
    target = get_target(db, code)
    rows = db.query(
        "SELECT year, actual_grams_milli, source FROM esg_target_progress"
        " WHERE target_id = ? ORDER BY year",
        (target["id"],),
    )
    years: list[dict[str, Any]] = []
    for row in rows:
        year, actual = int(row["year"]), int(row["actual_grams_milli"])
        path = path_value(
            int(target["base_grams_milli"]),
            int(target["target_grams_milli"]),
            int(target["base_year"]),
            int(target["target_year"]),
            year,
            str(target["pathway"]),
        )
        years.append(
            {
                "year": year,
                "actual_grams_milli": actual,
                "path_grams_milli": path,
                "variance_grams_milli": actual - path,
                "on_track": actual <= path,
                "reduction_vs_base_bps": ratio_bps(
                    int(target["base_grams_milli"]) - actual,
                    int(target["base_grams_milli"]),
                ),
                "source": str(row["source"]),
            }
        )
    latest = years[-1] if years else None
    remaining_years = int(target["target_year"]) - int(latest["year"]) if latest else None
    return {
        "code": code,
        "pathway": target["pathway"],
        "base_year": int(target["base_year"]),
        "base_grams_milli": int(target["base_grams_milli"]),
        "target_year": int(target["target_year"]),
        "target_grams_milli": int(target["target_grams_milli"]),
        "years": years,
        "latest_on_track": latest["on_track"] if latest else None,
        "required_from_latest_bps": (
            compound_rate_bps(
                int(latest["actual_grams_milli"]),
                int(target["target_grams_milli"]),
                remaining_years,
            )
            if latest and remaining_years and remaining_years > 0
            else None
        ),
    }
