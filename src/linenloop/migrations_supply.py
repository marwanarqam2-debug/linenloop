"""Schema migration v43: supply-chain operations.

Inbound dock scheduling, cross-dock flow-through, the returns
processing centre and the trolley/cage fleet. Everything here
references the existing operational tables (plants, suppliers,
customers, vehicles, carriers, routes, transfers, purchase orders,
deliveries, items) rather than copying them: an appointment points
at the purchase order it unloads, a cross-dock shipment at the
route it loads onto, a returns intake at the delivery it came back
on. Timestamps are operator-entered UTC moments stored as ISO
seconds; money is integer cents; quantities are integers with the
arithmetic invariants (sorted + damaged <= expected, graded =
received, loaded <= sorted) enforced by the domain and re-checked
by the doctor.
"""

from __future__ import annotations

SUPPLY_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        43,
        """
        CREATE TABLE dock_doors (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER NOT NULL REFERENCES plants(id),
            name TEXT NOT NULL,
            kind TEXT NOT NULL,
            open_time TEXT NOT NULL,
            close_time TEXT NOT NULL,
            max_pallets INTEGER NOT NULL,
            max_weight_grams INTEGER NOT NULL,
            detention_cents_per_quarter INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_dock_doors_plant ON dock_doors(plant_id, status);
        CREATE TABLE supplier_delivery_windows (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
            plant_id INTEGER NOT NULL REFERENCES plants(id),
            weekdays TEXT NOT NULL,
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            window_start TEXT NOT NULL,
            window_end TEXT NOT NULL,
            slot_minutes INTEGER NOT NULL,
            max_pallets INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_delivery_windows_supplier
            ON supplier_delivery_windows(supplier_id, plant_id, status);
        CREATE TABLE dock_appointments (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            door_id INTEGER NOT NULL REFERENCES dock_doors(id),
            direction TEXT NOT NULL,
            source_kind TEXT NOT NULL,
            supplier_id INTEGER REFERENCES suppliers(id),
            customer_id INTEGER REFERENCES customers(id),
            carrier_id INTEGER REFERENCES carriers(id),
            vehicle_id INTEGER REFERENCES vehicles(id),
            purchase_order_id INTEGER REFERENCES purchase_orders(id),
            transfer_id INTEGER REFERENCES transfers(id),
            route_id INTEGER REFERENCES routes(id),
            vehicle_registration TEXT NOT NULL DEFAULT '',
            scheduled_start TEXT NOT NULL,
            scheduled_end TEXT NOT NULL,
            pallets INTEGER NOT NULL,
            pieces INTEGER NOT NULL,
            weight_grams INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'requested',
            arrived_at TEXT,
            unloading_started_at TEXT,
            completed_at TEXT,
            late_minutes INTEGER NOT NULL DEFAULT 0,
            detention_minutes INTEGER NOT NULL DEFAULT 0,
            detention_cents INTEGER NOT NULL DEFAULT 0,
            reason TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_appointments_door
            ON dock_appointments(door_id, scheduled_start, status);
        CREATE INDEX idx_appointments_vehicle
            ON dock_appointments(vehicle_id, scheduled_start, status);
        CREATE TABLE crossdock_lanes (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER NOT NULL REFERENCES plants(id),
            name TEXT NOT NULL,
            inbound_door_id INTEGER NOT NULL REFERENCES dock_doors(id),
            outbound_door_id INTEGER NOT NULL REFERENCES dock_doors(id),
            max_pallets INTEGER NOT NULL,
            target_dwell_minutes INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_crossdock_lanes_plant ON crossdock_lanes(plant_id, status);
        CREATE TABLE crossdock_shipments (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            lane_id INTEGER NOT NULL REFERENCES crossdock_lanes(id),
            source_kind TEXT NOT NULL,
            supplier_id INTEGER REFERENCES suppliers(id),
            customer_id INTEGER REFERENCES customers(id),
            transfer_id INTEGER REFERENCES transfers(id),
            appointment_id INTEGER REFERENCES dock_appointments(id),
            destination_kind TEXT NOT NULL,
            destination_customer_id INTEGER REFERENCES customers(id),
            destination_plant_id INTEGER REFERENCES plants(id),
            route_id INTEGER REFERENCES routes(id),
            expected_at TEXT NOT NULL,
            received_at TEXT,
            sorting_started_at TEXT,
            staged_at TEXT,
            loaded_at TEXT,
            departed_at TEXT,
            pallets INTEGER NOT NULL,
            weight_grams INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'expected',
            held_from TEXT NOT NULL DEFAULT '',
            hold_reason TEXT NOT NULL DEFAULT '',
            dwell_minutes INTEGER,
            dwell_breach INTEGER,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_crossdock_shipments_lane
            ON crossdock_shipments(lane_id, status);
        CREATE TABLE crossdock_lines (
            id INTEGER PRIMARY KEY,
            shipment_id INTEGER NOT NULL REFERENCES crossdock_shipments(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            quantity_expected INTEGER NOT NULL,
            quantity_damaged INTEGER NOT NULL DEFAULT 0,
            quantity_sorted INTEGER NOT NULL DEFAULT 0,
            quantity_loaded INTEGER NOT NULL DEFAULT 0,
            UNIQUE (shipment_id, item_id)
        );
        CREATE TABLE crossdock_sorts (
            id INTEGER PRIMARY KEY,
            line_id INTEGER NOT NULL REFERENCES crossdock_lines(id),
            bin_code TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            sorted_at TEXT NOT NULL,
            actor TEXT NOT NULL
        );
        CREATE INDEX idx_crossdock_sorts_line ON crossdock_sorts(line_id, id);
        CREATE TABLE returns_centres (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER NOT NULL REFERENCES plants(id),
            name TEXT NOT NULL,
            daily_capacity_pieces INTEGER NOT NULL,
            wash_cents_per_piece INTEGER NOT NULL,
            repair_cents_per_piece INTEGER NOT NULL,
            downgrade_cents_per_piece INTEGER NOT NULL,
            disposal_cents_per_piece INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_returns_centres_plant ON returns_centres(plant_id, status);
        CREATE TABLE returns_intakes (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            centre_id INTEGER NOT NULL REFERENCES returns_centres(id),
            source_kind TEXT NOT NULL,
            customer_id INTEGER REFERENCES customers(id),
            supplier_id INTEGER REFERENCES suppliers(id),
            delivery_id INTEGER REFERENCES deliveries(id),
            crossdock_shipment_id INTEGER REFERENCES crossdock_shipments(id),
            received_at TEXT NOT NULL,
            declared_pieces INTEGER NOT NULL,
            counted_pieces INTEGER,
            counted_at TEXT,
            contaminated_pieces INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'received',
            reason TEXT NOT NULL DEFAULT '',
            closed_at TEXT,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_returns_intakes_centre
            ON returns_intakes(centre_id, received_at, status);
        CREATE TABLE returns_lines (
            id INTEGER PRIMARY KEY,
            intake_id INTEGER NOT NULL REFERENCES returns_intakes(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            quantity_received INTEGER NOT NULL,
            graded INTEGER NOT NULL DEFAULT 0,
            UNIQUE (intake_id, item_id)
        );
        CREATE TABLE returns_grade_counts (
            id INTEGER PRIMARY KEY,
            line_id INTEGER NOT NULL REFERENCES returns_lines(id),
            grade TEXT NOT NULL,
            disposition TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            graded_at TEXT NOT NULL,
            actor TEXT NOT NULL,
            UNIQUE (line_id, grade)
        );
        CREATE TABLE returns_dispositions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            intake_id INTEGER NOT NULL REFERENCES returns_intakes(id),
            line_id INTEGER NOT NULL REFERENCES returns_lines(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            grade TEXT NOT NULL,
            disposition TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            stock_from TEXT NOT NULL,
            handling_cents INTEGER NOT NULL,
            contaminated INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'routed',
            destination_ref TEXT NOT NULL DEFAULT '',
            routed_at TEXT NOT NULL,
            completed_at TEXT
        );
        CREATE INDEX idx_returns_dispositions_intake
            ON returns_dispositions(intake_id, status);
        CREATE TABLE trolleys (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL,
            home_plant_id INTEGER NOT NULL REFERENCES plants(id),
            name TEXT NOT NULL,
            capacity_pieces INTEGER NOT NULL,
            capacity_grams INTEGER NOT NULL,
            purchase_cost_cents INTEGER NOT NULL,
            acquired_on TEXT NOT NULL,
            useful_life_months INTEGER NOT NULL,
            service_interval_days INTEGER NOT NULL,
            last_service_on TEXT NOT NULL,
            last_inspection_on TEXT,
            status TEXT NOT NULL DEFAULT 'available',
            condition TEXT NOT NULL DEFAULT 'good',
            location_kind TEXT NOT NULL DEFAULT 'plant',
            location_plant_id INTEGER REFERENCES plants(id),
            location_customer_id INTEGER REFERENCES customers(id),
            location_vehicle_id INTEGER REFERENCES vehicles(id),
            location_supplier_id INTEGER REFERENCES suppliers(id),
            last_seen_at TEXT NOT NULL,
            lost_at TEXT,
            loss_reason TEXT NOT NULL DEFAULT '',
            writeoff_cents INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_trolleys_status ON trolleys(status, kind);
        CREATE INDEX idx_trolleys_customer
            ON trolleys(location_customer_id, status);
        CREATE TABLE trolley_movements (
            id INTEGER PRIMARY KEY,
            trolley_id INTEGER NOT NULL REFERENCES trolleys(id),
            from_kind TEXT NOT NULL,
            from_ref TEXT NOT NULL DEFAULT '',
            to_kind TEXT NOT NULL,
            to_ref TEXT NOT NULL DEFAULT '',
            load_pieces INTEGER NOT NULL DEFAULT 0,
            load_grams INTEGER NOT NULL DEFAULT 0,
            moved_at TEXT NOT NULL,
            actor TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_trolley_movements_trolley
            ON trolley_movements(trolley_id, id);
        CREATE TABLE trolley_maintenance (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            trolley_id INTEGER NOT NULL REFERENCES trolleys(id),
            kind TEXT NOT NULL,
            scheduled_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'scheduled',
            cost_cents INTEGER NOT NULL DEFAULT 0,
            completed_on TEXT,
            condition_after TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_trolley_maintenance_trolley
            ON trolley_maintenance(trolley_id, status);
        """,
    ),
)
