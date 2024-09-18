"""Scope 1/2/3 categorisation of existing emission records.

Categorisation is an effective-dated mapping from each recorded
utility kind to a scope and a category inside that scope, with the
rationale stated. It classifies the metering the plant already
records; it does not create emission records of its own. A kind
with no mapping in force is reported as uncategorised -- never
defaulted into scope 1 -- and a kind with no emission factor in
force is reported as unfactored with its quantity, so coverage
gaps are visible before a report is generated, not after assurance.
"""

from __future__ import annotations

from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, ValidationError
from linenloop.esg_common import CATEGORIES, audit, insert_child, meter_kind, stamp
from linenloop.esg_inventory import compute_inventory, mapping_on
from linenloop.sustainability import list_emission_factors
from linenloop.telemetry import METER_KINDS


@mutation
def add_scope_mapping(
    db: Database,
    actor: str,
    utility_kind: str,
    scope: int,
    category: str,
    effective_from: str,
    rationale: str,
) -> Row:
    """Map one utility kind to a scope/category from a date.

    One mapping per kind per effective date, mirroring emission
    factors: recategorising means a new effective-dated mapping,
    so reports for earlier periods keep the categorisation that
    was in force when their batches finished.
    """
    kind = meter_kind(utility_kind)
    if isinstance(scope, bool) or not isinstance(scope, int) or scope not in CATEGORIES:
        raise ValidationError(f"scope must be 1, 2 or 3: {scope!r}")
    category = v.require_choice(category, CATEGORIES[scope], f"scope {scope} category")
    effective = v.parse_date(effective_from, "effective from")
    existing = db.query_one(
        "SELECT id FROM esg_scope_mappings WHERE utility_kind = ? AND effective_from = ?",
        (kind, effective.isoformat()),
    )
    if existing:
        raise ConflictError(f"a {kind} scope mapping already applies from {effective}")
    row_id = insert_child(
        db,
        "esg_scope_mappings",
        {
            "utility_kind": kind,
            "scope": scope,
            "category": category,
            "effective_from": effective.isoformat(),
            "rationale": v.require_text(rationale, "rationale", 1000),
            "actor": actor,
            "created_at": stamp(),
        },
    )
    audit(
        db,
        actor,
        "esg_scope_mapping.create",
        "esg_scope_mapping",
        row_id,
        {"kind": kind, "scope": scope, "category": category},
    )
    return {
        "utility_kind": kind,
        "scope": scope,
        "category": category,
        "effective_from": effective.isoformat(),
        "rationale": rationale.strip(),
    }


def list_scope_mappings(db: Database, utility_kind: str | None = None) -> list[Row]:
    kind = meter_kind(utility_kind) if utility_kind else None
    return db.query(
        "SELECT utility_kind, scope, category, effective_from, rationale, actor"
        " FROM esg_scope_mappings WHERE (? IS NULL OR utility_kind = ?)"
        " ORDER BY utility_kind, effective_from",
        (kind, kind),
    )


def categorisation_report(
    db: Database, period_start: str, period_end: str, plant_code: str
) -> dict[str, Any]:
    """Per-kind coverage for a period: mapping, factor provenance, gaps.

    Every meter kind the plant can record is listed, including kinds
    with no activity in the period, so a missing mapping or factor
    is found by reading one report rather than by a failed audit.
    """
    inventory = compute_inventory(db, period_start, period_end, plant_code, (1, 2, 3))
    by_kind: dict[str, dict[str, Any]] = {}
    for line in inventory["lines"]:
        entry = by_kind.setdefault(
            str(line["utility_kind"]),
            {
                "utility_kind": line["utility_kind"],
                "quantity_milli": 0,
                "grams_milli": 0,
                "scopes": set(),
                "categories": set(),
                "factors": set(),
            },
        )
        entry["quantity_milli"] += int(line["quantity_milli"])
        entry["grams_milli"] += int(line["grams_milli"])
        entry["scopes"].add(int(line["scope"]))
        entry["categories"].add(str(line["category"]))
        if line["factor_grams_per_unit"] is not None:
            entry["factors"].add(
                (
                    int(line["factor_grams_per_unit"]),
                    str(line["factor_source"]),
                    str(line["factor_effective_from"]),
                )
            )
    kinds: list[dict[str, Any]] = []
    for kind in METER_KINDS:
        found = by_kind.get(kind)
        mapping = mapping_on(db, kind, period_end)
        kinds.append(
            {
                "utility_kind": kind,
                "quantity_milli": found["quantity_milli"] if found else 0,
                "grams_milli": found["grams_milli"] if found else 0,
                "scopes_in_period": sorted(found["scopes"]) if found else [],
                "categories_in_period": sorted(found["categories"]) if found else [],
                "mapping_on_period_end": (
                    {
                        "scope": int(mapping["scope"]),
                        "category": str(mapping["category"]),
                        "effective_from": str(mapping["effective_from"]),
                        "rationale": str(mapping["rationale"]),
                    }
                    if mapping
                    else None
                ),
                "factors_used": [
                    {
                        "grams_co2e_per_unit": grams,
                        "source": source,
                        "effective_from": effective,
                    }
                    for grams, source, effective in sorted(found["factors"])
                ]
                if found
                else [],
                "unfactored": kind in inventory["unfactored_kinds"],
                "uncategorised": bool(found and 0 in found["scopes"]),
            }
        )
    return {
        "period_start": inventory["period_start"],
        "period_end": inventory["period_end"],
        "plant_code": inventory["plant_code"],
        "kinds": kinds,
        "unfactored_kinds": inventory["unfactored_kinds"],
        "uncategorised_grams_milli": inventory["uncategorised_grams_milli"],
        "factor_table": list_emission_factors(db),
        "complete": inventory["complete"],
    }
