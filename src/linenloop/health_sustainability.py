"""Doctor checks for sustainability, disposals, wearers and room par."""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import count_check


def sustainability_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    if "textile_disposals" in table_set:
        count_check(
            db,
            checks,
            "disposal_mass",
            "SELECT COUNT(*) AS n FROM textile_disposals d"
            " JOIN items i ON i.id = d.item_id"
            " WHERE d.weight_grams <> d.quantity * i.weight_grams"
            " OR d.quantity <= 0",
            "disposal mass matches quantity and item weight",
            "{n} disposal(s) with inconsistent mass",
        )
        count_check(
            db,
            checks,
            "disposed_pieces_retired",
            "SELECT COUNT(*) AS n FROM textile_disposals d"
            " JOIN pieces p ON p.tag = d.piece_tag"
            " WHERE d.piece_tag <> '' AND p.status <> 'retired'",
            "disposed tagged pieces are retired",
            "{n} disposed piece(s) not retired",
        )
    if "emission_factors" in table_set:
        count_check(
            db,
            checks,
            "emission_factor_sources",
            "SELECT COUNT(*) AS n FROM emission_factors"
            " WHERE source = '' OR grams_co2e_per_unit < 0",
            "emission factors name their source",
            "{n} emission factor(s) without a source",
        )
        count_check(
            db,
            checks,
            "fitting_profiles",
            "SELECT COUNT(*) AS n FROM fitting_profiles WHERE sets_issued <= 0 OR size_label = ''",
            "fitting profiles carry a size and sets",
            "{n} fitting profile(s) incomplete",
        )
        count_check(
            db,
            checks,
            "room_type_model",
            "SELECT COUNT(*) AS n FROM room_types"
            " WHERE rooms <= 0 OR occupancy_bps NOT BETWEEN 1 AND 10000"
            " OR par_sets_milli < 1000",
            "room-type par inputs are in range",
            "{n} room type(s) with out-of-range inputs",
        )
    return checks
