"""Shared textile vocabulary, parsing and arithmetic.

The five textile modules speak one language: fibre blends as basis
points summing to the whole cloth, pH and colourfastness in tenths,
severities ranked minor < major < critical, and verdicts derived from
the worst severity present. Keeping the vocabularies and the small
calculations (blend parsing, trend slope, discounted replacement cost)
here means a spec, a programme check and a lab gate cannot drift into
disagreeing about what the numbers mean.
"""

from __future__ import annotations

import math
from datetime import date

from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.errors import ValidationError
from linenloop.records import fetch_by_code

FIBRES = (
    "cotton",
    "polyester",
    "linen",
    "viscose",
    "modal",
    "lyocell",
    "elastane",
    "nylon",
    "acrylic",
    "wool",
    "silk",
    "aramid",
    "polypropylene",
)
WEAVES = (
    "plain",
    "percale",
    "twill",
    "satin",
    "dobby",
    "jacquard",
    "terry",
    "waffle",
    "rib",
    "jersey",
    "herringbone",
)
FINISHES = (
    "none",
    "softener",
    "starch",
    "soil_release",
    "antimicrobial",
    "flame_retardant",
    "water_repellent",
    "crease_resist",
    "optical_brightener",
    "calendered",
    "sanforised",
    "mercerised",
)
CHEMICAL_KINDS = (
    "detergent",
    "alkali",
    "chlorine_bleach",
    "peroxide_bleach",
    "enzyme",
    "softener",
    "sour_neutraliser",
    "optical_brightener",
)
MECHANICAL_LEVELS = ("gentle", "normal", "vigorous")
SEVERITIES = ("minor", "major", "critical")
SPEC_STATUSES = ("draft", "approved", "superseded", "withdrawn")
PROGRAMME_STATUSES = ("active", "retired")
LAB_KINDS = ("shrinkage", "colourfastness", "tensile", "gsm")
# Lab kinds where a rising metric is good news; the rest worsen upwards.
_HIGHER_IS_BETTER = frozenset({"colourfastness", "tensile"})


def severity_rank(severity: str) -> int:
    return SEVERITIES.index(severity) if severity in SEVERITIES else -1


def worst_severity(severities: list[str]) -> str:
    """The worst of a list, or ``none`` -- the headline a check reports."""
    if not severities:
        return "none"
    return max(severities, key=severity_rank)


def verdict_for(severities: list[str]) -> str:
    """Pass with no violations, warn on minors only, fail otherwise.

    A minor breach (a degree or two hot) is an operator decision; a
    major or critical one damages cloth, so the gate fails closed.
    """
    worst = worst_severity(severities)
    if worst == "none":
        return "pass"
    return "warn" if worst == "minor" else "fail"


def parse_blend(text: str) -> dict[str, int]:
    """Parse ``cotton=60,polyester=40`` into fibre -> basis points.

    Percentages may carry one decimal (``52.5``); the blend must sum
    to exactly 100 percent because a spec that accounts for 97% of the
    cloth is a purchasing dispute waiting to happen.
    """
    blend: dict[str, int] = {}
    for part in text.split(","):
        name, sep, share = part.partition("=")
        fibre = v.require_choice(name.strip(), FIBRES, "fibre") if name.strip() else ""
        if not sep or not fibre:
            raise ValidationError(f"blend entries look like fibre=percent: {part!r}")
        if fibre in blend:
            raise ValidationError(f"blend names fibre {fibre} twice")
        try:
            percent = float(share.strip())
        except ValueError:
            raise ValidationError(f"blend share is not a number: {part!r}") from None
        if not math.isfinite(percent) or percent <= 0 or percent > 100:
            raise ValidationError(f"blend share must be in (0, 100]: {part!r}")
        basis_points = round(percent * 100)
        if abs(percent * 100 - basis_points) > 0.001:
            raise ValidationError(f"blend share has too many decimals: {part!r}")
        blend[fibre] = basis_points
    if not blend:
        raise ValidationError("a blend names at least one fibre")
    total = sum(blend.values())
    if total != 10000:
        raise ValidationError(f"blend must sum to 100 percent, not {total / 100:g}")
    return blend


def blend_text(blend: dict[str, int]) -> str:
    """Render basis points back as ``cotton=60,polyester=40`` (largest first)."""
    ordered = sorted(blend.items(), key=lambda pair: (-pair[1], pair[0]))
    return ",".join(f"{fibre}={bps / 100:g}" for fibre, bps in ordered)


def parse_finishes(text: str) -> tuple[str, ...]:
    """Parse a comma list of finishes; ``none`` excludes every other."""
    if not text.strip():
        return ("none",)
    finishes: list[str] = []
    for part in text.split(","):
        finish = v.require_choice(part.strip(), FINISHES, "finish")
        if finish in finishes:
            raise ValidationError(f"finishes name {finish} twice")
        finishes.append(finish)
    if "none" in finishes and len(finishes) > 1:
        raise ValidationError("finish 'none' cannot combine with other finishes")
    return tuple(finishes)


def parse_chemicals(text: str) -> dict[str, int]:
    """Parse ``alkali=12,detergent=8`` into kind -> ml per kg of load."""
    doses: dict[str, int] = {}
    if not text.strip():
        return doses
    for part in text.split(","):
        name, sep, dose = part.partition("=")
        if not sep or not name.strip():
            raise ValidationError(f"chemical entries look like kind=ml_per_kg: {part!r}")
        kind = v.require_choice(name.strip(), CHEMICAL_KINDS, "chemical kind")
        if kind in doses:
            raise ValidationError(f"chemicals name {kind} twice")
        try:
            amount = int(dose.strip())
        except ValueError:
            raise ValidationError(f"chemical dose is not a number: {part!r}") from None
        doses[kind] = v.require_int(amount, f"{kind} dose ml per kg", 1, 500)
    return doses


def require_ph_tenths(value: int, field: str) -> int:
    return v.require_int(value, field, 40, 140)


def require_temp_c(value: int, field: str = "temperature C") -> int:
    return v.require_int(value, field, 20, 95)


def spec_row(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        "SELECT s.*, i.code AS item_code FROM textile_specs s"
        " JOIN items i ON i.id = s.item_id WHERE s.code = ?",
        code,
        "textile spec",
        "spec code",
    )


def programme_row(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        "SELECT * FROM textile_programmes WHERE code = ?",
        code,
        "wash programme",
        "programme code",
    )


def spec_blend(db: Database, spec_id: int) -> dict[str, int]:
    rows = db.query(
        "SELECT fibre, percent_bps FROM textile_spec_fibres WHERE spec_id = ?", (spec_id,)
    )
    return {str(r["fibre"]): int(r["percent_bps"]) for r in rows}


def spec_finishes(db: Database, spec_id: int) -> list[str]:
    rows = db.query(
        "SELECT finish FROM textile_spec_finishes WHERE spec_id = ? ORDER BY finish",
        (spec_id,),
    )
    return [str(r["finish"]) for r in rows]


def programme_chemicals(db: Database, programme_id: int) -> dict[str, int]:
    rows = db.query(
        "SELECT chemical_kind, dose_ml_per_kg FROM textile_programme_chemicals"
        " WHERE programme_id = ?",
        (programme_id,),
    )
    return {str(r["chemical_kind"]): int(r["dose_ml_per_kg"]) for r in rows}


def decorate_spec(db: Database, row: Row) -> Row:
    """Attach blend/finishes so a spec reads as one engineering record."""
    blend = spec_blend(db, int(row["id"]))
    row["blend"] = blend
    row["blend_text"] = blend_text(blend)
    row["finishes"] = spec_finishes(db, int(row["id"]))
    row["dominant_fibre"] = max(blend, key=lambda f: blend[f]) if blend else ""
    row.update(blend_profile(blend))
    return row


def decorate_programme(db: Database, row: Row) -> Row:
    row["chemicals"] = programme_chemicals(db, int(row["id"]))
    return row


def share_bps(part: int, whole: int) -> int:
    """Basis-point share, rounded half up; zero whole reads as zero."""
    if whole <= 0:
        return 0
    return (part * 10000 + whole // 2) // whole


def trend_slope_per_30d(points: list[tuple[date, float]]) -> float:
    """Least-squares slope of value against time, scaled to 30 days.

    One point (or several on one day) has no trend; returning zero
    rather than dividing by a zero variance keeps callers honest --
    they report ``flat`` and the sample size alongside.
    """
    if len(points) < 2:
        return 0.0
    origin = points[0][0]
    xs = [float((day - origin).days) for day, _ in points]
    ys = [value for _, value in points]
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    variance = sum((x - mean_x) ** 2 for x in xs)
    if variance == 0:
        return 0.0
    slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True)) / variance
    return round(slope * 30, 4)


def trend_direction(kind: str, slope_per_30d: float) -> str:
    if slope_per_30d == 0:
        return "flat"
    improving = slope_per_30d > 0 if kind in _HIGHER_IS_BETTER else slope_per_30d < 0
    return "improving" if improving else "worsening"


def replacement_npv_cents(
    replacement_cents: int,
    life_washes: int,
    remaining_washes: int,
    discount_bps: int,
    washes_per_year: int,
) -> int:
    """Present cost of buying new to cover the remaining washes.

    Buying new now also buys the washes beyond the horizon, so the
    residual value of the new piece after ``remaining_washes`` --
    straight-line over its life -- is credited back, discounted at
    the annual rate over the years those washes take. That credit is
    what makes repair-versus-replace a fair fight instead of
    comparing a patch against a whole new piece.
    """
    if remaining_washes <= 0:
        return replacement_cents
    residual = replacement_cents * (life_washes - remaining_washes) / life_washes
    years = remaining_washes / washes_per_year
    discounted = residual / (1 + discount_bps / 10000) ** years
    value: float = replacement_cents - discounted
    return round(value)


_SYNTHETIC = frozenset({"polyester", "elastane", "nylon", "acrylic", "aramid", "polypropylene"})
_NATURAL = frozenset({"cotton", "linen", "wool", "silk"})


def blend_profile(blend: dict[str, int]) -> Row:
    """Synthetic/natural/regenerated shares of a blend, in basis points.

    The split predicts behaviour the single dominant fibre hides: a
    60/40 cotton-polyester sheet shrinks and scorches like neither
    parent, and purchasing reads the synthetic share as price exposure.
    """
    synthetic = sum(bps for fibre, bps in blend.items() if fibre in _SYNTHETIC)
    natural = sum(bps for fibre, bps in blend.items() if fibre in _NATURAL)
    return {
        "synthetic_bps": synthetic,
        "natural_bps": natural,
        "regenerated_bps": sum(blend.values()) - synthetic - natural,
    }


def gsm_band(gsm: int) -> str:
    """Weight band operators use when handling cloth: light to heavy."""
    if gsm < 120:
        return "light"
    if gsm < 200:
        return "medium"
    if gsm < 400:
        return "heavy"
    return "extra_heavy"


def ph_label(ph_tenths: int) -> str:
    """Plain-language pH: neutral, mildly or strongly alkaline/acidic."""
    if ph_tenths < 55:
        return "strongly_acidic"
    if ph_tenths < 65:
        return "mildly_acidic"
    if ph_tenths <= 75:
        return "neutral"
    if ph_tenths <= 105:
        return "mildly_alkaline"
    return "strongly_alkaline"
