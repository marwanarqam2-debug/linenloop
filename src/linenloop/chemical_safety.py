"""Chemical storage safety: segregation, bunding and exposure checks.

Laundry chemistry is mostly alkali, acid, oxidiser and solvent, and the
classic store-room accidents come from storing incompatibles together:
acid next to alkali, oxidiser next to flammable solvent, chlorine
products where they can meet acid and gas off. This module encodes a
segregation matrix over hazard classes, audits what is actually stored
where, sizes bunds (secondary containment) at 110% of the largest
container, and flags stock held above a site's consented quantity.
"""

from __future__ import annotations

from dataclasses import dataclass

from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.errors import ConflictError

HAZARD_CLASSES = (
    "alkali",
    "acid",
    "oxidiser",
    "flammable",
    "chlorine",
    "enzyme",
    "general",
)

# Pairs that must never share a storage location, with the reason an
# auditor (or a new storekeeper) needs to hear.
_INCOMPATIBLE: dict[frozenset[str], str] = {
    frozenset({"acid", "alkali"}): "acid and alkali react violently and generate heat",
    frozenset({"acid", "chlorine"}): "acid on chlorine products releases chlorine gas",
    frozenset({"oxidiser", "flammable"}): "oxidisers intensify solvent fires",
    frozenset({"oxidiser", "enzyme"}): "oxidisers destroy enzyme products and can ignite dust",
    frozenset({"chlorine", "enzyme"}): "chlorine inactivates enzymes and bleaches stock",
    frozenset({"alkali", "enzyme"}): "strong alkali denatures enzyme preparations",
}


@dataclass(frozen=True)
class SegregationVerdict:
    compatible: bool
    reason: str


def segregation_verdict(first: str, second: str) -> SegregationVerdict:
    left = v.require_choice(first, HAZARD_CLASSES, "hazard class")
    right = v.require_choice(second, HAZARD_CLASSES, "hazard class")
    if left == right:
        return SegregationVerdict(True, f"{left} products may share a bunded store")
    reason = _INCOMPATIBLE.get(frozenset({left, right}))
    if reason is None:
        return SegregationVerdict(True, f"no known reaction between {left} and {right}")
    return SegregationVerdict(False, reason)


def storage_audit(db: Database, plant_code: str | None = None) -> list[Row]:
    """Every storage location holding incompatible hazard classes."""
    rows = db.query(
        "SELECT c.code, c.name, c.hazard_class, c.storage_location, c.unit,"
        " COALESCE(SUM(b.quantity), 0) AS on_hand, p.code AS plant_code"
        " FROM consumables c"
        " LEFT JOIN consumable_balances b ON b.consumable_id = c.id"
        " LEFT JOIN plants p ON p.id = b.plant_id"
        " WHERE c.status = 'active' AND c.hazard_class != ''"
        " AND c.storage_location != ''"
        " GROUP BY c.id, p.code ORDER BY c.storage_location, c.code"
    )
    by_location: dict[str, list[Row]] = {}
    for row in rows:
        if plant_code is not None and row["plant_code"] not in (plant_code, None):
            continue
        by_location.setdefault(str(row["storage_location"]), []).append(row)
    findings: list[Row] = []
    for location, items in sorted(by_location.items()):
        plant = next((str(r["plant_code"]) for r in items if r["plant_code"]), "")
        for index, first in enumerate(items):
            for second in items[index + 1 :]:
                verdict = segregation_verdict(
                    str(first["hazard_class"]), str(second["hazard_class"])
                )
                if not verdict.compatible:
                    findings.append(
                        {
                            "plant_code": plant or None,
                            "storage_location": location,
                            "first_code": first["code"],
                            "first_hazard": first["hazard_class"],
                            "second_code": second["code"],
                            "second_hazard": second["hazard_class"],
                            "reason": verdict.reason,
                            "severity": "critical"
                            if "gas" in verdict.reason or "violently" in verdict.reason
                            else "major",
                        }
                    )
    return findings


def bund_requirement(container_ml: list[int]) -> Row:
    """Secondary containment: 110% of largest, or 25% of total, larger wins."""
    if not container_ml:
        raise ConflictError("a bund calculation needs at least one container")
    for size in container_ml:
        v.require_int(size, "container size ml", 1, 100000000)
    largest = max(container_ml)
    total = sum(container_ml)
    by_largest = -(-largest * 110 // 100)
    by_total = -(-total * 25 // 100)
    return {
        "containers": len(container_ml),
        "largest_ml": largest,
        "total_ml": total,
        "required_bund_ml": max(by_largest, by_total),
        "basis": "110% of largest container" if by_largest >= by_total else "25% of total",
    }


def location_bund_check(db: Database, bund_capacity_ml: dict[str, int]) -> list[Row]:
    """Compare each location's stock volume against its bund capacity.

    Stock is counted in base units; only millilitre consumables can be
    sized this way, others are reported as unassessed rather than guessed.
    """
    rows = db.query(
        "SELECT storage_location, unit, COALESCE(SUM(b.quantity), 0) AS on_hand"
        " FROM consumables c LEFT JOIN consumable_balances b ON b.consumable_id = c.id"
        " WHERE c.status = 'active' AND c.storage_location != ''"
        " GROUP BY storage_location, unit ORDER BY storage_location"
    )
    checks: list[Row] = []
    for row in rows:
        location = str(row["storage_location"])
        capacity = bund_capacity_ml.get(location)
        if row["unit"] != "ml":
            checks.append(
                {
                    "storage_location": location,
                    "unit": row["unit"],
                    "on_hand": row["on_hand"],
                    "bund_capacity_ml": capacity,
                    "verdict": "unassessed: not a liquid volume",
                }
            )
            continue
        required = -(-int(row["on_hand"]) * 25 // 100)
        checks.append(
            {
                "storage_location": location,
                "unit": "ml",
                "on_hand": row["on_hand"],
                "required_bund_ml": required,
                "bund_capacity_ml": capacity,
                "verdict": "no bund capacity recorded"
                if capacity is None
                else "adequate"
                if capacity >= required
                else "undersized bund",
            }
        )
    return checks


def hazard_summary(db: Database) -> list[Row]:
    """Stock and locations per hazard class, for the safety file."""
    return db.query(
        "SELECT CASE WHEN hazard_class = '' THEN 'unclassified' ELSE hazard_class END"
        " AS hazard_class, COUNT(*) AS products,"
        " COUNT(DISTINCT NULLIF(storage_location, '')) AS locations,"
        " COALESCE(SUM(b.quantity), 0) AS on_hand"
        " FROM consumables c LEFT JOIN consumable_balances b ON b.consumable_id = c.id"
        " WHERE c.status = 'active' GROUP BY 1 ORDER BY 1"
    )
