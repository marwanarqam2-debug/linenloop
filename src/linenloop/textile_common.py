"""Textile row helpers over the shared vocabulary.

Vocabulary, parsing and pure arithmetic live in
:mod:`linenloop.textile_vocabulary` and are re-exported here;
this module keeps the database row fetchers and decorators.

Original note: shared textile vocabulary, parsing and arithmetic.

The five textile modules speak one language: fibre blends as basis
points summing to the whole cloth, pH and colourfastness in tenths,
severities ranked minor < major < critical, and verdicts derived from
the worst severity present. Keeping the vocabularies and the small
calculations (blend parsing, trend slope, discounted replacement cost)
here means a spec, a programme check and a lab gate cannot drift into
disagreeing about what the numbers mean.
"""

from __future__ import annotations

from linenloop.db import Database, Row
from linenloop.records import fetch_by_code
from linenloop.textile_trends import (
    replacement_npv_cents,
    trend_direction,
    trend_slope_per_30d,
)
from linenloop.textile_vocabulary import (
    CHEMICAL_KINDS,
    FIBRES,
    FINISHES,
    LAB_KINDS,
    MECHANICAL_LEVELS,
    PROGRAMME_STATUSES,
    SEVERITIES,
    SPEC_STATUSES,
    WEAVES,
    blend_profile,
    blend_text,
    gsm_band,
    parse_blend,
    parse_chemicals,
    parse_finishes,
    ph_label,
    require_ph_tenths,
    require_temp_c,
    severity_rank,
    share_bps,
    verdict_for,
    worst_severity,
)

__all__ = [
    "CHEMICAL_KINDS",
    "FIBRES",
    "FINISHES",
    "LAB_KINDS",
    "MECHANICAL_LEVELS",
    "PROGRAMME_STATUSES",
    "SEVERITIES",
    "SPEC_STATUSES",
    "WEAVES",
    "blend_profile",
    "blend_text",
    "decorate_programme",
    "decorate_spec",
    "gsm_band",
    "parse_blend",
    "parse_chemicals",
    "parse_finishes",
    "ph_label",
    "programme_chemicals",
    "programme_row",
    "replacement_npv_cents",
    "require_ph_tenths",
    "require_temp_c",
    "severity_rank",
    "share_bps",
    "spec_blend",
    "spec_finishes",
    "spec_row",
    "trend_direction",
    "trend_slope_per_30d",
    "verdict_for",
    "worst_severity",
]

# Lab kinds where a rising metric is good news; the rest worsen upwards.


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


# Basis-point shares delegate to linenloop.arithmetic.
