"""Schema migration v19: piece-level traceability.

Individually tagged pieces (barcode or RFID) sit underneath the pooled
stock balances: the pool says how many sheets are at a site, the piece
register says which ones, how often each has been washed, and where it
was last seen. Every scan writes an immutable piece event so a batch,
site or date can be traced forwards (where did these pieces go?) and
backwards (what shared a wash with this piece?) for infection control.
"""

from __future__ import annotations

PIECE_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        19,
        """
        CREATE TABLE pieces (
            id INTEGER PRIMARY KEY,
            tag TEXT NOT NULL UNIQUE,
            tag_kind TEXT NOT NULL DEFAULT 'barcode',
            item_id INTEGER NOT NULL REFERENCES items(id),
            status TEXT NOT NULL DEFAULT 'plant_clean',
            plant_id INTEGER REFERENCES plants(id),
            customer_id INTEGER REFERENCES customers(id),
            site_id INTEGER REFERENCES customer_sites(id),
            batch_id INTEGER REFERENCES wash_batches(id),
            delivery_id INTEGER REFERENCES deliveries(id),
            commissioned_on TEXT NOT NULL,
            wash_count INTEGER NOT NULL DEFAULT 0,
            last_scan_at TEXT,
            last_location TEXT NOT NULL DEFAULT '',
            retired_on TEXT,
            retirement_reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE piece_events (
            id INTEGER PRIMARY KEY,
            piece_id INTEGER NOT NULL REFERENCES pieces(id),
            event_kind TEXT NOT NULL,
            from_status TEXT NOT NULL DEFAULT '',
            to_status TEXT NOT NULL,
            plant_id INTEGER REFERENCES plants(id),
            customer_id INTEGER REFERENCES customers(id),
            site_id INTEGER REFERENCES customer_sites(id),
            batch_id INTEGER REFERENCES wash_batches(id),
            delivery_id INTEGER REFERENCES deliveries(id),
            scanned_at TEXT NOT NULL,
            actor TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'manual',
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE scan_imports (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            source TEXT NOT NULL DEFAULT 'handheld',
            event_kind TEXT NOT NULL,
            plant_id INTEGER REFERENCES plants(id),
            customer_id INTEGER REFERENCES customers(id),
            site_id INTEGER REFERENCES customer_sites(id),
            batch_id INTEGER REFERENCES wash_batches(id),
            delivery_id INTEGER REFERENCES deliveries(id),
            scanned_at TEXT NOT NULL,
            total_lines INTEGER NOT NULL DEFAULT 0,
            accepted INTEGER NOT NULL DEFAULT 0,
            anomalies INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'complete',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE scan_lines (
            id INTEGER PRIMARY KEY,
            import_id INTEGER NOT NULL REFERENCES scan_imports(id),
            line_number INTEGER NOT NULL,
            tag TEXT NOT NULL,
            outcome TEXT NOT NULL,
            piece_id INTEGER REFERENCES pieces(id),
            detail TEXT NOT NULL DEFAULT '',
            UNIQUE (import_id, line_number)
        );
        CREATE TABLE piece_life_rules (
            item_id INTEGER PRIMARY KEY REFERENCES items(id),
            max_washes INTEGER,
            max_age_days INTEGER,
            warn_washes INTEGER,
            warn_age_days INTEGER,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE piece_losses (
            id INTEGER PRIMARY KEY,
            piece_id INTEGER NOT NULL REFERENCES pieces(id),
            customer_id INTEGER REFERENCES customers(id),
            site_id INTEGER REFERENCES customer_sites(id),
            declared_on TEXT NOT NULL,
            last_seen_at TEXT,
            days_missing INTEGER NOT NULL DEFAULT 0,
            replacement_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'declared',
            recovered_on TEXT,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_pieces_item_status ON pieces(item_id, status);
        CREATE INDEX idx_pieces_customer ON pieces(customer_id, site_id, status);
        CREATE INDEX idx_pieces_batch ON pieces(batch_id);
        CREATE INDEX idx_piece_events_piece ON piece_events(piece_id, scanned_at);
        CREATE INDEX idx_piece_events_batch ON piece_events(batch_id, event_kind);
        CREATE INDEX idx_piece_events_site ON piece_events(site_id, scanned_at);
        CREATE INDEX idx_scan_lines_import ON scan_lines(import_id, outcome);
        CREATE INDEX idx_piece_losses_customer ON piece_losses(customer_id, status);
        """,
    ),
)
