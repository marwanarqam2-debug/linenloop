"""Schema migration v53: international operations.

One operator runs plants in several countries. This round adds the
registry that makes that explicit -- regions and countries (ISO,
currency and language are operator-entered data, never hardcoded
country rules), effective-dated plant assignments carrying each
plant's timezone, commodity codes and effective-dated tariff tables,
cross-border stock transfers whose customs declarations snapshot the
duty arithmetic line by line, language packs for documents (English
source strings, translations as data, placeholder-checked), delivery
windows in plant-local time converted to UTC exactly across DST, and
compliance reports that reconcile to the transfers they summarise.

Money stays USD cents everywhere: declared values, specific duty and
minimum duty are integer cents, ad-valorem duty is basis points of
the declared value, and no figure is ever a float.
"""

from __future__ import annotations

INTL_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        53,
        """
        CREATE TABLE intl_regions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE intl_countries (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            region_id INTEGER NOT NULL REFERENCES intl_regions(id),
            iso2 TEXT NOT NULL UNIQUE,
            currency_code TEXT NOT NULL,
            default_language TEXT NOT NULL,
            timezone TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_intl_countries_region ON intl_countries(region_id, status);
        CREATE TABLE intl_plant_assignments (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER NOT NULL REFERENCES plants(id),
            country_id INTEGER NOT NULL REFERENCES intl_countries(id),
            role TEXT NOT NULL,
            timezone TEXT NOT NULL,
            effective_from TEXT NOT NULL,
            effective_to TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            ended_by TEXT NOT NULL DEFAULT '',
            ended_on TEXT NOT NULL DEFAULT '',
            end_reason TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_intl_assignments_plant
            ON intl_plant_assignments(plant_id, role, effective_from);
        CREATE TABLE intl_commodity_codes (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            description TEXT NOT NULL,
            unit TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE intl_tariff_rates (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            origin_country_id INTEGER NOT NULL REFERENCES intl_countries(id),
            dest_country_id INTEGER NOT NULL REFERENCES intl_countries(id),
            commodity_id INTEGER NOT NULL REFERENCES intl_commodity_codes(id),
            rate_bps INTEGER NOT NULL,
            specific_cents_per_unit INTEGER NOT NULL DEFAULT 0,
            minimum_duty_cents INTEGER NOT NULL DEFAULT 0,
            effective_from TEXT NOT NULL,
            effective_to TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            source TEXT NOT NULL,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_intl_tariffs_lane ON intl_tariff_rates(
            origin_country_id, dest_country_id, commodity_id, effective_from);
        CREATE TABLE intl_transfers (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            origin_plant_id INTEGER NOT NULL REFERENCES plants(id),
            dest_plant_id INTEGER NOT NULL REFERENCES plants(id),
            origin_country_id INTEGER NOT NULL REFERENCES intl_countries(id),
            dest_country_id INTEGER NOT NULL REFERENCES intl_countries(id),
            status TEXT NOT NULL DEFAULT 'draft',
            ship_on TEXT NOT NULL,
            expected_on TEXT NOT NULL,
            pieces INTEGER NOT NULL DEFAULT 0,
            declared_cents INTEGER NOT NULL DEFAULT 0,
            duty_cents INTEGER NOT NULL DEFAULT 0,
            weight_grams INTEGER NOT NULL DEFAULT 0,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            declared_by TEXT NOT NULL DEFAULT '',
            declared_on TEXT NOT NULL DEFAULT '',
            received_on TEXT NOT NULL DEFAULT '',
            cancel_reason TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_intl_transfers_lane
            ON intl_transfers(dest_country_id, ship_on, status);
        CREATE TABLE intl_transfer_lines (
            id INTEGER PRIMARY KEY,
            transfer_id INTEGER NOT NULL REFERENCES intl_transfers(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            commodity_id INTEGER NOT NULL REFERENCES intl_commodity_codes(id),
            quantity INTEGER NOT NULL,
            unit_value_cents INTEGER NOT NULL,
            declared_cents INTEGER NOT NULL,
            weight_grams INTEGER NOT NULL DEFAULT 0,
            tariff_rate_id INTEGER REFERENCES intl_tariff_rates(id),
            rate_bps INTEGER,
            specific_cents_per_unit INTEGER,
            minimum_duty_cents INTEGER,
            duty_cents INTEGER NOT NULL DEFAULT 0,
            UNIQUE (transfer_id, item_id, commodity_id)
        );
        CREATE INDEX idx_intl_transfer_lines ON intl_transfer_lines(transfer_id);
        CREATE TABLE intl_transfer_events (
            id INTEGER PRIMARY KEY,
            transfer_id INTEGER NOT NULL REFERENCES intl_transfers(id),
            from_status TEXT NOT NULL,
            to_status TEXT NOT NULL,
            actor TEXT NOT NULL,
            on_date TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE intl_customs_declarations (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            transfer_id INTEGER NOT NULL REFERENCES intl_transfers(id),
            status TEXT NOT NULL DEFAULT 'draft',
            broker_ref TEXT NOT NULL DEFAULT '',
            filed_by TEXT NOT NULL DEFAULT '',
            filed_on TEXT NOT NULL DEFAULT '',
            declared_cents INTEGER NOT NULL,
            duty_cents INTEGER NOT NULL,
            lines_count INTEGER NOT NULL,
            decided_by TEXT NOT NULL DEFAULT '',
            decided_on TEXT NOT NULL DEFAULT '',
            decision_note TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_intl_declarations_transfer
            ON intl_customs_declarations(transfer_id, status);
        CREATE TABLE intl_declaration_events (
            id INTEGER PRIMARY KEY,
            declaration_id INTEGER NOT NULL REFERENCES intl_customs_declarations(id),
            from_status TEXT NOT NULL,
            to_status TEXT NOT NULL,
            actor TEXT NOT NULL,
            on_date TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE intl_languages (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            native_name TEXT NOT NULL,
            direction TEXT NOT NULL DEFAULT 'ltr',
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE intl_templates (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            document_kind TEXT NOT NULL,
            source_language TEXT NOT NULL DEFAULT 'en',
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE intl_template_strings (
            id INTEGER PRIMARY KEY,
            template_id INTEGER NOT NULL REFERENCES intl_templates(id),
            string_key TEXT NOT NULL,
            source_text TEXT NOT NULL,
            placeholders TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (template_id, string_key)
        );
        CREATE TABLE intl_translations (
            id INTEGER PRIMARY KEY,
            template_id INTEGER NOT NULL REFERENCES intl_templates(id),
            language_id INTEGER NOT NULL REFERENCES intl_languages(id),
            string_key TEXT NOT NULL,
            translated_text TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            translator TEXT NOT NULL,
            reviewed_by TEXT NOT NULL DEFAULT '',
            reviewed_on TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (template_id, language_id, string_key)
        );
        CREATE INDEX idx_intl_translations ON intl_translations(template_id, language_id);
        CREATE TABLE intl_delivery_windows (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER NOT NULL REFERENCES plants(id),
            country_id INTEGER NOT NULL REFERENCES intl_countries(id),
            weekdays TEXT NOT NULL,
            local_start TEXT NOT NULL,
            local_end TEXT NOT NULL,
            timezone TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_intl_windows_plant ON intl_delivery_windows(plant_id, status);
        CREATE TABLE intl_schedule_exceptions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            window_id INTEGER NOT NULL REFERENCES intl_delivery_windows(id),
            on_date TEXT NOT NULL,
            kind TEXT NOT NULL,
            local_start TEXT NOT NULL DEFAULT '',
            local_end TEXT NOT NULL DEFAULT '',
            reason TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (window_id, on_date)
        );
        CREATE TABLE intl_compliance_reports (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            country_id INTEGER REFERENCES intl_countries(id),
            status TEXT NOT NULL DEFAULT 'draft',
            transfers INTEGER NOT NULL DEFAULT 0,
            declared_cents INTEGER NOT NULL DEFAULT 0,
            duty_cents INTEGER NOT NULL DEFAULT 0,
            held INTEGER NOT NULL DEFAULT 0,
            rejected INTEGER NOT NULL DEFAULT 0,
            missing_declarations INTEGER NOT NULL DEFAULT 0,
            incomplete_languages INTEGER NOT NULL DEFAULT 0,
            generated_by TEXT NOT NULL,
            generated_at TEXT NOT NULL,
            finalised_by TEXT NOT NULL DEFAULT '',
            finalised_on TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE intl_compliance_lines (
            id INTEGER PRIMARY KEY,
            report_id INTEGER NOT NULL REFERENCES intl_compliance_reports(id),
            country_id INTEGER NOT NULL REFERENCES intl_countries(id),
            transfers INTEGER NOT NULL,
            declared_cents INTEGER NOT NULL,
            duty_cents INTEGER NOT NULL,
            held INTEGER NOT NULL,
            missing_declarations INTEGER NOT NULL,
            UNIQUE (report_id, country_id)
        );
        """,
    ),
)
