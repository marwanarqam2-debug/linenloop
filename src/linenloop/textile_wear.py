"""Wash wear modelling, programme economics and care labels.

Compatibility asks whether one wash damages cloth; this module asks
what a programme costs over the cloth's life. A wear index scores the
recipe's aggressiveness (heat, pH distance from neutral, mechanical
action, bleach, alkali, duration) in integer points; the spec's
expected life is rated at the reference index, so a harsher programme
shortens projected life and raises the replacement amortisation every
wash carries. The constants are stated model assumptions, not physics:
they exist so programme choices compare on one scale, and the lab
trend is where the plant checks the model against measured cloth.
"""

from __future__ import annotations

from linenloop import textile_common as tc
from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.items import get_item
from linenloop.textile_compatibility import evaluate
from linenloop.textile_programmes import get_programme, list_programmes
from linenloop.textile_specs import get_spec

# Wear points of the reference programme a spec's life is rated at:
# roughly a 55C, pH 10, normal-action standard wash.
REFERENCE_WEAR_POINTS = 600
_MECHANICAL_POINTS = {"gentle": 0, "normal": 100, "vigorous": 200}
# Standard care-label wash temperatures; a spec maximum rounds down.
_LABEL_TEMPS = (30, 40, 50, 60, 70, 95)
_IRON_C = {
    "cotton": 200,
    "linen": 200,
    "polyester": 150,
    "nylon": 150,
    "viscose": 150,
    "modal": 150,
    "lyocell": 150,
    "acrylic": 110,
    "elastane": 110,
    "wool": 110,
    "silk": 110,
    "aramid": 150,
    "polypropylene": 110,
}


def wear_points(programme: Row, chemicals: dict[str, int]) -> Row:
    """Aggressiveness of a recipe, broken down by contributor."""
    parts = {
        "temperature": max(int(programme["temp_c"]) - 40, 0) * 10,
        "ph": abs(int(programme["ph_tenths"]) - 70) * 5,
        "mechanical": _MECHANICAL_POINTS[str(programme["mechanical_action"])],
        "chlorine": 200 if chemicals.get("chlorine_bleach", 0) > 0 else 0,
        "peroxide": 100 if chemicals.get("peroxide_bleach", 0) > 0 else 0,
        "alkali": chemicals.get("alkali", 0) * 5,
        "duration": int(programme["duration_minutes"]),
    }
    total = sum(parts.values())
    return {
        "points": total,
        "wear_index": total / 100,
        "parts": parts,
        "band": "gentle" if total < 400 else ("standard" if total <= 800 else "harsh"),
    }


def projected_life_washes(expected_life_washes: int, points: int) -> int:
    """Life under a programme, capped at twice the rated life.

    The cap stops a near-zero wear score from promising immortality;
    calendar ageing and handling losses kill cloth the wash spares.
    """
    v.require_int(expected_life_washes, "expected life washes", 1, 1000)
    projected = round(expected_life_washes * REFERENCE_WEAR_POINTS / max(points, 1))
    return max(1, min(projected, expected_life_washes * 2))


def wash_cost_cents(
    programme: Row,
    chemicals: dict[str, int],
    weight_grams: int,
    energy_cents_per_kwh: int = 25,
    chemical_cents_per_litre: int = 300,
    water_cents_per_kg: int = 4,
) -> Row:
    """Utility and chemical cost of washing one piece, in cents.

    Energy heats an assumed 10 litres per kg from 15C to programme
    temperature; chemicals price by dosed volume. Labour and machine
    capital are deliberately excluded -- they do not vary with the
    recipe choices this comparison exists to judge.
    """
    v.require_int(weight_grams, "weight grams", 1, 100000)
    v.require_int(energy_cents_per_kwh, "energy cents per kwh", 0, 10000)
    v.require_int(chemical_cents_per_litre, "chemical cents per litre", 0, 100000)
    v.require_int(water_cents_per_kg, "water cents per kg", 0, 10000)
    kg = weight_grams / 1000
    kwh = kg * 10 * 4.186 * max(int(programme["temp_c"]) - 15, 0) / 3600
    energy = kwh * energy_cents_per_kwh
    chemical = sum(chemicals.values()) * kg * chemical_cents_per_litre / 1000
    water = kg * water_cents_per_kg
    return {
        "energy_cents": round(energy, 2),
        "chemical_cents": round(chemical, 2),
        "water_cents": round(water, 2),
        "total_cents": round(energy + chemical + water, 2),
        "kwh": round(kwh, 4),
    }


def programme_economics(
    db: Database,
    spec_code: str,
    programme_code: str,
    washes_per_year: int = 52,
    **cost_kwargs: int,
) -> Row:
    """Total cost per wash of a spec under a programme, life included."""
    v.require_int(washes_per_year, "washes per year", 1, 366)
    spec = get_spec(db, spec_code)
    programme = get_programme(db, programme_code)
    item = get_item(db, str(spec["item_code"]))
    wear = wear_points(programme, programme["chemicals"])
    life = projected_life_washes(int(spec["expected_life_washes"]), int(wear["points"]))
    violations = evaluate(spec, programme, programme["chemicals"])
    verdict = tc.verdict_for([str(item_v["severity"]) for item_v in violations])
    weight = int(item["weight_grams"]) or 500
    wash = wash_cost_cents(programme, programme["chemicals"], weight, **cost_kwargs)
    amortisation = int(item["replacement_cents"]) / life
    total = float(wash["total_cents"]) + amortisation
    return {
        "spec_code": spec_code,
        "programme_code": programme_code,
        "item_code": spec["item_code"],
        "verdict": verdict,
        "wear_points": wear["points"],
        "wear_band": wear["band"],
        "rated_life_washes": spec["expected_life_washes"],
        "projected_life_washes": life,
        "wash_cost_cents": wash["total_cents"],
        "replacement_per_wash_cents": round(amortisation, 2),
        "total_per_wash_cents": round(total, 2),
        "annual_cost_cents": round(total * washes_per_year),
    }


def compare_programmes(db: Database, spec_code: str) -> list[Row]:
    """Active programmes for a spec, compatible first, then cheapest.

    A refused programme still appears -- with its verdict -- because
    hiding it would hide how much the safe choice costs.
    """
    rows = [
        programme_economics(db, spec_code, str(p["code"]))
        for p in list_programmes(db, status="active")
    ]
    rank = {"pass": 0, "warn": 1, "fail": 2}
    return sorted(
        rows,
        key=lambda r: (
            rank[str(r["verdict"])],
            float(r["total_per_wash_cents"]),
            str(r["programme_code"]),
        ),
    )


def care_label(db: Database, spec_code: str) -> Row:
    """Customer-facing care guidance derived from the spec limits.

    The label temperature rounds the spec maximum down to a standard
    care temperature, bleach guidance follows the spec permissions,
    and iron temperature follows the dominant fibre -- the label can
    never promise more than the engineering record allows.
    """
    spec = get_spec(db, spec_code)
    label_temp = max(t for t in _LABEL_TEMPS if t <= int(spec["max_temp_c"]))
    if spec["chlorine_allowed"]:
        bleach = "bleach allowed"
    elif spec["peroxide_allowed"]:
        bleach = "oxygen bleach only"
    else:
        bleach = "do not bleach"
    tumble = {
        "gentle": "tumble dry low",
        "normal": "tumble dry medium",
        "vigorous": "tumble dry high",
    }[str(spec["mechanical_limit"])]
    dominant = str(spec["dominant_fibre"])
    iron = _IRON_C.get(dominant, 150)
    symbols = [f"wash at {label_temp}C", bleach, tumble, f"iron at {iron}C"]
    if dominant in ("wool", "silk"):
        symbols.append("dry clean or gentle hand wash")
    return {
        "spec_code": spec_code,
        "item_code": spec["item_code"],
        "blend_text": spec["blend_text"],
        "wash_temp_c": label_temp,
        "bleach": bleach,
        "tumble": tumble,
        "iron_temp_c": iron,
        "symbols": symbols,
        "label_text": "; ".join(symbols),
    }


def temperature_sweep(db: Database, spec_code: str, programme_code: str) -> list[Row]:
    """Projected life if the programme ran hotter or cooler.

    Temperature is the lever operators actually turn; the sweep prices
    each five-degree step in washes of life so the trade is explicit.
    """
    spec = get_spec(db, spec_code)
    programme = get_programme(db, programme_code)
    rows: list[Row] = []
    for temp_c in (30, 40, 50, 60, 70, 80, 90):
        variant = {**programme, "temp_c": temp_c}
        wear = wear_points(variant, programme["chemicals"])
        rows.append(
            {
                "temp_c": temp_c,
                "wear_points": wear["points"],
                "projected_life_washes": projected_life_washes(
                    int(spec["expected_life_washes"]), int(wear["points"])
                ),
                "within_spec": temp_c <= int(spec["max_temp_c"]),
            }
        )
    return rows


def fibre_heat_risk(db: Database, spec_code: str) -> Row:
    """Heat-sensitive fibre share: elastane, wool and silk scorch first."""
    spec = get_spec(db, spec_code)
    sensitive = sum(int(spec["blend"].get(fibre, 0)) for fibre in ("elastane", "wool", "silk"))
    return {
        "spec_code": spec_code,
        "heat_sensitive_bps": sensitive,
        "max_temp_c": spec["max_temp_c"],
        "risk": "high" if sensitive >= 2000 else ("medium" if sensitive > 0 else "low"),
    }
