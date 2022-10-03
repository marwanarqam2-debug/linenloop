"""Schema migration v22: sustainability and textile lifecycle.

Carbon factors are operator-entered with their source named, never
invented by the software: the factor table records who supplied each
factor and from when it applies, so a carbon figure can always be
traced to the factor behind it. Intensity targets are per plant and
metric. Textile end-of-life routes are recorded as disposals with
mass, so the mass balance can be reconciled against pieces retired
and stock written off. Wearers carry fitting profiles per item, and
hotel room types carry the pieces-per-room model behind par levels.
"""

from __future__ import annotations

SUSTAINABILITY_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        22,
        """
        CREATE TABLE emission_factors (
            id INTEGER PRIMARY KEY,
            utility_kind TEXT NOT NULL,
            grams_co2e_per_unit INTEGER NOT NULL,
            effective_from TEXT NOT NULL,
            source TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (utility_kind, effective_from)
        );
        CREATE TABLE sustainability_targets (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER REFERENCES plants(id),
            metric TEXT NOT NULL,
            target_milli INTEGER NOT NULL,
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE textile_disposals (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            item_id INTEGER NOT NULL REFERENCES items(id),
            piece_tag TEXT NOT NULL DEFAULT '',
            quantity INTEGER NOT NULL,
            weight_grams INTEGER NOT NULL,
            route TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            destination TEXT NOT NULL DEFAULT '',
            disposed_on TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_disposals_item ON textile_disposals(item_id, disposed_on);
        CREATE TABLE wearers (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            site_id INTEGER REFERENCES customer_sites(id),
            name TEXT NOT NULL,
            department TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE TABLE fitting_profiles (
            id INTEGER PRIMARY KEY,
            wearer_id INTEGER NOT NULL REFERENCES wearers(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            size_label TEXT NOT NULL,
            sets_issued INTEGER NOT NULL DEFAULT 1,
            measured_on TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            UNIQUE (wearer_id, item_id)
        );
        CREATE TABLE size_exchanges (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            wearer_id INTEGER NOT NULL REFERENCES wearers(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            from_size TEXT NOT NULL,
            to_size TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            exchanged_on TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE room_types (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            site_id INTEGER REFERENCES customer_sites(id),
            name TEXT NOT NULL,
            rooms INTEGER NOT NULL,
            occupancy_bps INTEGER NOT NULL DEFAULT 10000,
            par_sets_milli INTEGER NOT NULL DEFAULT 3000,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE TABLE room_type_lines (
            id INTEGER PRIMARY KEY,
            room_type_id INTEGER NOT NULL REFERENCES room_types(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            pieces_per_room_milli INTEGER NOT NULL,
            UNIQUE (room_type_id, item_id)
        );
        """,
    ),
)
