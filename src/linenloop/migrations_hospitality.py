"""Schema migration v41: the hospitality vertical.

Four subsystems share one migration because they share anchors:
occupancy forecasts hang off customer/site/plant and the round-N
room types; banqueting orders and towel programmes hang off the
same anchors; seasonal staffing hangs off the plant. Money is
integer USD cents everywhere, rates are basis points, quantities
per guest/room are milli-units -- no float ever reaches a column.
Balances that must conserve (towel pools, event lines) are columns,
not derived views, so health checks can assert the conservation
the domain enforces on write.
"""

from __future__ import annotations

HOSPITALITY_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        41,
        """
        CREATE TABLE occupancy_forecasts (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            site_id INTEGER NOT NULL REFERENCES customer_sites(id),
            plant_id INTEGER NOT NULL REFERENCES plants(id),
            name TEXT NOT NULL, period_start TEXT NOT NULL,
            period_end TEXT NOT NULL, source TEXT NOT NULL,
            confidence_bps INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'draft',
            supersedes_id INTEGER REFERENCES occupancy_forecasts(id),
            published_at TEXT, published_by TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE INDEX idx_occ_fc_site ON occupancy_forecasts(site_id, status, period_start);
        CREATE TABLE occupancy_forecast_lines (
            id INTEGER PRIMARY KEY,
            forecast_id INTEGER NOT NULL REFERENCES occupancy_forecasts(id),
            room_type_id INTEGER NOT NULL REFERENCES room_types(id),
            stay_date TEXT NOT NULL, occupied_rooms INTEGER NOT NULL,
            arrivals INTEGER NOT NULL, departures INTEGER NOT NULL,
            guests INTEGER NOT NULL, changeover_bps INTEGER NOT NULL,
            UNIQUE (forecast_id, room_type_id, stay_date)
        );
        CREATE INDEX idx_occ_line_date ON occupancy_forecast_lines(stay_date, room_type_id);
        CREATE TABLE occupancy_actuals (
            id INTEGER PRIMARY KEY,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            site_id INTEGER NOT NULL REFERENCES customer_sites(id),
            room_type_id INTEGER NOT NULL REFERENCES room_types(id),
            stay_date TEXT NOT NULL, occupied_rooms INTEGER NOT NULL,
            arrivals INTEGER NOT NULL, departures INTEGER NOT NULL,
            guests INTEGER NOT NULL, source TEXT NOT NULL,
            recorded_by TEXT NOT NULL, created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL, UNIQUE (room_type_id, stay_date)
        );
        CREATE INDEX idx_occ_actual_site ON occupancy_actuals(site_id, stay_date);
        CREATE TABLE occupancy_actual_corrections (
            id INTEGER PRIMARY KEY,
            actual_id INTEGER NOT NULL REFERENCES occupancy_actuals(id),
            old_occupied_rooms INTEGER NOT NULL, new_occupied_rooms INTEGER NOT NULL,
            old_guests INTEGER NOT NULL, new_guests INTEGER NOT NULL,
            reason TEXT NOT NULL, actor TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE occupancy_demand_runs (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            forecast_id INTEGER NOT NULL REFERENCES occupancy_forecasts(id),
            total_pieces INTEGER NOT NULL, total_weight_grams INTEGER NOT NULL,
            total_value_cents INTEGER NOT NULL, room_nights INTEGER NOT NULL,
            stay_dates INTEGER NOT NULL, created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE occupancy_demand_lines (
            id INTEGER PRIMARY KEY,
            run_id INTEGER NOT NULL REFERENCES occupancy_demand_runs(id),
            stay_date TEXT NOT NULL, item_id INTEGER NOT NULL REFERENCES items(id),
            pieces INTEGER NOT NULL, weight_grams INTEGER NOT NULL,
            value_cents INTEGER NOT NULL, UNIQUE (run_id, stay_date, item_id)
        );
        CREATE INDEX idx_demand_line_date ON occupancy_demand_lines(stay_date, item_id);
        CREATE TABLE event_packages (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            customer_id INTEGER REFERENCES customers(id),
            name TEXT NOT NULL, kind TEXT NOT NULL,
            base_price_cents INTEGER NOT NULL, min_guests INTEGER NOT NULL,
            max_guests INTEGER, setup_fee_cents INTEGER NOT NULL,
            teardown_fee_cents INTEGER NOT NULL,
            damage_fee_cents INTEGER NOT NULL,
            valid_from TEXT, valid_to TEXT,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE event_package_lines (
            id INTEGER PRIMARY KEY,
            package_id INTEGER NOT NULL REFERENCES event_packages(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            qty_per_guest_milli INTEGER NOT NULL,
            unit_price_cents INTEGER NOT NULL, spare_bps INTEGER NOT NULL,
            UNIQUE (package_id, item_id)
        );
        CREATE TABLE event_orders (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            site_id INTEGER NOT NULL REFERENCES customer_sites(id),
            plant_id INTEGER NOT NULL REFERENCES plants(id),
            contract_id INTEGER REFERENCES contracts(id),
            package_id INTEGER REFERENCES event_packages(id),
            name TEXT NOT NULL, kind TEXT NOT NULL, venue TEXT NOT NULL,
            event_date TEXT NOT NULL, starts_at TEXT NOT NULL,
            ends_at TEXT NOT NULL, setup_at TEXT NOT NULL,
            teardown_at TEXT NOT NULL, guests INTEGER NOT NULL,
            base_price_cents INTEGER NOT NULL, setup_fee_cents INTEGER NOT NULL,
            teardown_fee_cents INTEGER NOT NULL, damage_fee_cents INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            cancellation_fee_cents INTEGER NOT NULL DEFAULT 0,
            cancelled_on TEXT, cancel_reason TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE INDEX idx_event_site ON event_orders(site_id, event_date, status);
        CREATE INDEX idx_event_plant ON event_orders(plant_id, event_date, status);
        CREATE TABLE event_order_lines (
            id INTEGER PRIMARY KEY,
            order_id INTEGER NOT NULL REFERENCES event_orders(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            source TEXT NOT NULL, quantity INTEGER NOT NULL,
            unit_price_cents INTEGER NOT NULL,
            replacement_cents INTEGER NOT NULL,
            delivered_qty INTEGER NOT NULL DEFAULT 0,
            returned_qty INTEGER NOT NULL DEFAULT 0,
            damaged_qty INTEGER NOT NULL DEFAULT 0,
            lost_qty INTEGER NOT NULL DEFAULT 0,
            UNIQUE (order_id, item_id)
        );
        CREATE TABLE event_tasks (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            order_id INTEGER NOT NULL REFERENCES event_orders(id),
            kind TEXT NOT NULL, scheduled_at TEXT NOT NULL,
            crew_size INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
            completed_at TEXT, completed_by TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL
        );
        CREATE INDEX idx_event_task_day ON event_tasks(scheduled_at, status);
        CREATE TABLE event_bills (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            order_id INTEGER NOT NULL REFERENCES event_orders(id),
            issued_on TEXT NOT NULL, due_on TEXT NOT NULL,
            subtotal_cents INTEGER NOT NULL, tax_bps INTEGER NOT NULL,
            tax_cents INTEGER NOT NULL, total_cents INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'issued',
            issued_by TEXT NOT NULL, paid_on TEXT,
            payment_method TEXT NOT NULL DEFAULT '',
            void_reason TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL
        );
        CREATE INDEX idx_event_bill_order ON event_bills(order_id, status);
        CREATE TABLE event_bill_lines (
            id INTEGER PRIMARY KEY,
            bill_id INTEGER NOT NULL REFERENCES event_bills(id),
            kind TEXT NOT NULL, item_id INTEGER REFERENCES items(id),
            description TEXT NOT NULL, quantity INTEGER NOT NULL,
            unit_price_cents INTEGER NOT NULL, amount_cents INTEGER NOT NULL
        );
        CREATE TABLE towel_programmes (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            site_id INTEGER NOT NULL REFERENCES customer_sites(id),
            plant_id INTEGER NOT NULL REFERENCES plants(id),
            name TEXT NOT NULL, kind TEXT NOT NULL,
            max_loss_bps INTEGER NOT NULL,
            expected_daily_issues INTEGER NOT NULL,
            exchange_cadence_days INTEGER NOT NULL,
            starts_on TEXT NOT NULL, ends_on TEXT,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE INDEX idx_towel_prog_plant ON towel_programmes(plant_id, status);
        CREATE TABLE towel_pool_items (
            id INTEGER PRIMARY KEY,
            programme_id INTEGER NOT NULL REFERENCES towel_programmes(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            allocated_qty INTEGER NOT NULL, min_clean INTEGER NOT NULL,
            clean_on_hand INTEGER NOT NULL, in_use INTEGER NOT NULL DEFAULT 0,
            soiled_awaiting INTEGER NOT NULL DEFAULT 0,
            in_laundry INTEGER NOT NULL DEFAULT 0,
            lost_total INTEGER NOT NULL DEFAULT 0,
            damaged_total INTEGER NOT NULL DEFAULT 0,
            issued_total INTEGER NOT NULL DEFAULT 0,
            returned_total INTEGER NOT NULL DEFAULT 0,
            UNIQUE (programme_id, item_id)
        );
        CREATE TABLE towel_exchange_points (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            programme_id INTEGER NOT NULL REFERENCES towel_programmes(id),
            name TEXT NOT NULL, location_label TEXT NOT NULL,
            capacity_pieces INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            opened_on TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE towel_exchanges (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            point_id INTEGER NOT NULL REFERENCES towel_exchange_points(id),
            programme_id INTEGER NOT NULL REFERENCES towel_programmes(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            exchanged_on TEXT NOT NULL, clean_issued INTEGER NOT NULL,
            soiled_returned INTEGER NOT NULL, damaged_returned INTEGER NOT NULL,
            lost_reported INTEGER NOT NULL, guests_served INTEGER NOT NULL,
            actor TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE INDEX idx_towel_exchange_prog ON towel_exchanges(programme_id, exchanged_on);
        CREATE TABLE towel_replenishments (
            id INTEGER PRIMARY KEY,
            programme_id INTEGER NOT NULL REFERENCES towel_programmes(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            kind TEXT NOT NULL, quantity INTEGER NOT NULL,
            moved_on TEXT NOT NULL, actor TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE towel_counts (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            programme_id INTEGER NOT NULL REFERENCES towel_programmes(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            counted_on TEXT NOT NULL, counted_clean INTEGER NOT NULL,
            counted_in_use INTEGER NOT NULL, counted_soiled INTEGER NOT NULL,
            book_clean INTEGER NOT NULL, book_in_use INTEGER NOT NULL,
            book_soiled INTEGER NOT NULL, variance_pieces INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'recorded',
            recorded_by TEXT NOT NULL, decided_by TEXT NOT NULL DEFAULT '',
            reason TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL
        );
        CREATE TABLE season_profiles (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            plant_id INTEGER NOT NULL REFERENCES plants(id),
            name TEXT NOT NULL, kind TEXT NOT NULL,
            starts_on TEXT NOT NULL, ends_on TEXT NOT NULL,
            demand_multiplier_bps INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE INDEX idx_season_plant ON season_profiles(plant_id, status, starts_on);
        CREATE TABLE season_role_standards (
            id INTEGER PRIMARY KEY,
            profile_id INTEGER NOT NULL REFERENCES season_profiles(id),
            role TEXT NOT NULL, pieces_per_hour INTEGER NOT NULL,
            share_bps INTEGER NOT NULL, min_staff INTEGER NOT NULL,
            max_staff INTEGER NOT NULL, shift_minutes INTEGER NOT NULL,
            hourly_cost_cents INTEGER NOT NULL, UNIQUE (profile_id, role)
        );
        CREATE TABLE staffing_plans (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            profile_id INTEGER NOT NULL REFERENCES season_profiles(id),
            plant_id INTEGER NOT NULL REFERENCES plants(id),
            period_start TEXT NOT NULL, period_end TEXT NOT NULL,
            base_pieces_per_day INTEGER NOT NULL,
            base_grams_per_day INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL, approved_by TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_staffing_plant ON staffing_plans(plant_id, status, period_start);
        CREATE TABLE staffing_plan_lines (
            id INTEGER PRIMARY KEY,
            plan_id INTEGER NOT NULL REFERENCES staffing_plans(id),
            plan_date TEXT NOT NULL, role TEXT NOT NULL,
            demand_pieces INTEGER NOT NULL, demand_grams INTEGER NOT NULL,
            occupancy_pieces INTEGER NOT NULL, event_pieces INTEGER NOT NULL,
            towel_pieces INTEGER NOT NULL, base_pieces INTEGER NOT NULL,
            required_minutes INTEGER NOT NULL, required_staff INTEGER NOT NULL,
            planned_staff INTEGER NOT NULL, unmet_staff INTEGER NOT NULL,
            rostered_staff INTEGER NOT NULL, rostered_minutes INTEGER NOT NULL,
            gap_staff INTEGER NOT NULL, cost_cents INTEGER NOT NULL,
            UNIQUE (plan_id, plan_date, role)
        );
        CREATE INDEX idx_staffing_line_date ON staffing_plan_lines(plan_date, role);
        """,
    ),
)
