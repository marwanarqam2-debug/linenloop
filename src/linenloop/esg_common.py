"""Shared arithmetic and plumbing for ESG reporting (sustainability II).

Emissions are stored as integer milli-grams CO2e (``grams_milli``):
batch metering quantities are milli-units and emission factors are
whole grams per unit, so ``quantity_milli * grams_per_unit`` is exact
milli-grams with no rounding anywhere in the inventory. Floats and
bools are refused as emission figures at every boundary, exactly as
floats are refused as money in finance II, and no figure in this
round has a silent default: boundaries, scopes, bases, pathways and
as-of dates are explicit or the call refuses. Kinds with no factor
in force, or no scope mapping, are named in every result -- never
zeroed, never guessed into a scope.

The one rounding rule is the house rule (half away from zero, once,
at the final division) via :mod:`linenloop.arithmetic`; splits that
must sum to a total use largest-remainder allocation from
:mod:`linenloop.energy_common` so customer statements reconcile to
the plant total to the milli-gram.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from fractions import Fraction
from typing import Any

from linenloop import validation as v
from linenloop.arithmetic import BPS_WHOLE, ratio_bps, round_div
from linenloop.db import Database, Row, utc_now
from linenloop.energy_common import largest_remainder
from linenloop.errors import ValidationError
from linenloop.plants import get_plant
from linenloop.records import create_coded, ensure_new_code, fetch_by_code, list_select
from linenloop.telemetry import METER_KINDS

__all__ = [
    "BOUNDARIES",
    "CATEGORIES",
    "SCOPES",
    "audit",
    "canonical_hash",
    "compound_rate_bps",
    "create_row",
    "format_grams_milli",
    "get_row",
    "insert_child",
    "largest_remainder",
    "list_rows",
    "parse_scopes",
    "path_value",
    "plant_id_for",
    "ratio_bps",
    "require_grams_milli",
    "require_year",
    "round_div",
    "scopes_text",
    "stamp",
]

SCOPES = (1, 2, 3)
BOUNDARIES = ("operational_control", "financial_control", "equity_share")
# Closed category vocabularies per scope. A category outside its
# scope's set is refused: "purchased_electricity" filed under scope 1
# is a categorisation error an assurer would flag, not a spelling.
CATEGORIES: dict[int, tuple[str, ...]] = {
    1: ("stationary_combustion", "mobile_combustion", "fugitive", "process"),
    2: (
        "purchased_electricity",
        "purchased_steam",
        "purchased_heat",
        "purchased_cooling",
    ),
    3: (
        "purchased_goods",
        "fuel_energy_related",
        "upstream_transport",
        "waste_generated",
        "business_travel",
        "employee_commuting",
        "downstream_transport",
        "end_of_life_treatment",
        "other_upstream",
        "other_downstream",
    ),
}
MAX_GRAMS_MILLI = 10**18


def require_grams_milli(value: int, field: str, minimum: int | None = None) -> int:
    """An integer milli-gram figure; bools and floats are not emissions."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{field} must be integer milli-grams, not {type(value).__name__}")
    if abs(value) > MAX_GRAMS_MILLI:
        raise ValidationError(f"{field} is unreasonably large: {value}")
    return v.require_int(value, field, minimum=minimum)


def require_year(value: int, field: str = "year") -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{field} must be a whole year, not {type(value).__name__}")
    return v.require_int(value, field, 1990, 2100)


def parse_scopes(text: str, field: str = "scopes") -> tuple[int, ...]:
    """Parse an explicit scope set like ``1,2,3``; empty is refused.

    There is no default scope set: a report that silently covered
    only scope 1 and 2 would understate the inventory it claims.
    """
    scopes: list[int] = []
    for part in text.split(","):
        token = part.strip()
        if token not in ("1", "2", "3"):
            raise ValidationError(f"{field} entries must be 1, 2 or 3: {text!r}")
        scope = int(token)
        if scope in scopes:
            raise ValidationError(f"{field} names scope {scope} twice")
        scopes.append(scope)
    if not scopes:
        raise ValidationError(f"{field} must name at least one scope")
    return tuple(sorted(scopes))


def scopes_text(scopes: Sequence[int]) -> str:
    return ",".join(str(scope) for scope in scopes)


def plant_id_for(db: Database, plant_code: str) -> int | None:
    """Resolve an explicit boundary plant: a code, or ``ALL`` for every plant."""
    cleaned = plant_code.strip()
    if cleaned == "ALL":
        return None
    if not cleaned:
        raise ValidationError("plant must be a plant code or ALL")
    return int(get_plant(db, cleaned)["id"])


def plant_code_of(db: Database, plant_id: object) -> str:
    if plant_id is None:
        return "ALL"
    row = db.query_one("SELECT code FROM plants WHERE id = ?", (plant_id,))
    return str(row["code"]) if row else ""


def format_grams_milli(grams_milli: int) -> str:
    """Milli-grams as an exact decimal gram string (``8400000`` -> ``8400``)."""
    require_grams_milli(grams_milli, "grams")
    sign = "-" if grams_milli < 0 else ""
    whole, fraction = divmod(abs(grams_milli), 1000)
    if fraction == 0:
        return f"{sign}{whole}"
    return f"{sign}{whole}.{fraction:03d}".rstrip("0")


def canonical_hash(fields: Mapping[str, object]) -> str:
    """SHA-256 of a record's canonical JSON form, for evidence manifests."""
    payload = json.dumps(dict(fields), sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def path_value(
    base_grams_milli: int,
    target_grams_milli: int,
    base_year: int,
    target_year: int,
    year: int,
    pathway: str,
) -> int:
    """Target-path value for ``year``, exact rational, rounded once.

    Linear interpolation is a straight fraction between base and
    target. Compound interpolation applies the exact rational annual
    retention factor implied by the endpoints only where it is
    rational in closed form -- it generally is not -- so the compound
    path is defined by the required annual rate in basis points
    (see :func:`compound_rate_bps`) applied year by year with exact
    fractions, which is reproducible and auditable. Years outside
    the base..target span clamp to the nearer endpoint value; the
    caller reports the year, so the clamp is never silent.
    """
    if year <= base_year:
        return base_grams_milli
    if year >= target_year:
        return target_grams_milli
    span = target_year - base_year
    elapsed = year - base_year
    if pathway == "linear":
        exact = Fraction(base_grams_milli) + Fraction(
            (target_grams_milli - base_grams_milli) * elapsed, span
        )
        return round_div(exact.numerator, exact.denominator)
    rate_bps = compound_rate_bps(base_grams_milli, target_grams_milli, span)
    exact = Fraction(base_grams_milli) * Fraction(BPS_WHOLE - rate_bps, BPS_WHOLE) ** elapsed
    return round_div(exact.numerator, exact.denominator)


def compound_rate_bps(base_grams_milli: int, target_grams_milli: int, years: int) -> int:
    """Smallest whole-bps annual reduction reaching the target in ``years``.

    Binary search on integer basis points with exact fraction
    comparison: the returned rate is the minimum stated rate whose
    compound path lands at or below the target, so quoting it never
    overstates what the pathway requires. A target at or above the
    base needs no reduction and reads as zero.
    """
    v.require_int(years, "years", minimum=1)
    if target_grams_milli >= base_grams_milli:
        return 0
    low, high = 0, BPS_WHOLE
    while low < high:
        mid = (low + high) // 2
        landed = Fraction(base_grams_milli) * Fraction(BPS_WHOLE - mid, BPS_WHOLE) ** years
        if landed <= target_grams_milli:
            high = mid
        else:
            low = mid + 1
    return low


def create_row(
    db: Database,
    actor: str,
    table: str,
    entity: str,
    label: str,
    values: dict[str, object],
    detail: dict[str, object] | None = None,
) -> int:
    """Insert one coded ESG row with duplicate check and audit (records helper)."""
    return create_coded(db, actor, table, entity, label, values, detail)


def insert_child(db: Database, table: str, values: Mapping[str, Any]) -> int:
    """Insert a child row; column names are caller code literals, values bound."""
    columns = ", ".join(values)
    marks = ", ".join("?" for _ in values)
    cursor = db.execute(
        f"INSERT INTO {table} ({columns}) VALUES ({marks})",  # noqa: S608
        tuple(values.values()),
    )
    return int(cursor.lastrowid or 0)


def get_row(db: Database, select: str, code: str, label: str) -> Row:
    return fetch_by_code(db, f"{select} WHERE x.code = ?", code, label, f"{label} code")


def list_rows(
    db: Database, select: str, order_by: str, limit: int, *filters: tuple[str, object]
) -> list[Row]:
    return list_select(db, select, order_by, limit, *filters)


def audit(
    db: Database,
    actor: str,
    action: str,
    entity: str,
    row_id: int | None,
    detail: Mapping[str, object],
) -> None:
    db.audit(actor, action, entity, row_id, dict(detail))


def stamp() -> str:
    return utc_now()


def ensure_code(db: Database, table: str, code: str, label: str) -> None:
    ensure_new_code(db, table, code, label)


def meter_kind(value: str) -> str:
    return v.require_choice(value, METER_KINDS, "utility kind")
