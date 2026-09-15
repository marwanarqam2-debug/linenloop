"""Export table specifications: which tables and columns a snapshot carries.

Order matters: parents before children so import satisfies foreign keys.
Core tables live here; later domains declare theirs in sibling
``export_spec_*`` modules composed below in migration order.
"""

from __future__ import annotations

from linenloop import (
    export_spec_access,
    export_spec_addons,
    export_spec_agri,
    export_spec_analytics,
    export_spec_attire,
    export_spec_biddesk,
    export_spec_campus,
    export_spec_capital,
    export_spec_careedu,
    export_spec_circular,
    export_spec_civic,
    export_spec_clinic,
    export_spec_commercial,
    export_spec_construction,
    export_spec_customer,
    export_spec_dataplat,
    export_spec_defence,
    export_spec_depot,
    export_spec_efleet,
    export_spec_energy,
    export_spec_esg,
    export_spec_events,
    export_spec_factory,
    export_spec_finance,
    export_spec_finance2,
    export_spec_flow,
    export_spec_foodbev,
    export_spec_franchise,
    export_spec_healthcare,
    export_spec_hospitality,
    export_spec_intl,
    export_spec_leisure,
    export_spec_logistics,
    export_spec_maritime,
    export_spec_market,
    export_spec_operations,
    export_spec_people,
    export_spec_people2,
    export_spec_pharma,
    export_spec_pieces,
    export_spec_platform,
    export_spec_portal,
    export_spec_production,
    export_spec_purchasing,
    export_spec_resilience,
    export_spec_retail,
    export_spec_risk,
    export_spec_simulation,
    export_spec_smartplant,
    export_spec_sourcing,
    export_spec_spc,
    export_spec_stay,
    export_spec_success,
    export_spec_supply,
    export_spec_sustainability,
    export_spec_telemetry,
    export_spec_tenancy,
    export_spec_tenders,
    export_spec_textile,
    export_spec_warehouse,
    export_spec_workflow,
    export_spec_workforce,
    export_spec_workwear,
)

TABLES: dict[str, tuple[str, ...]] = {
    "customers": (
        "id",
        "code",
        "name",
        "kind",
        "email",
        "phone",
        "address",
        "status",
        "credit_limit_cents",
        "payment_terms_days",
        "created_at",
    ),
    "items": (
        "id",
        "code",
        "name",
        "category",
        "size_label",
        "fabric",
        "weight_grams",
        "rental_cents",
        "replacement_cents",
        "wash_program",
        "status",
        "created_at",
    ),
    "plants": (
        "id",
        "code",
        "name",
        "address",
        "latitude",
        "longitude",
        "daily_capacity_grams",
        "is_default",
        "status",
        "created_at",
    ),
    "machines": (
        "id",
        "code",
        "plant_id",
        "name",
        "kind",
        "capacity_grams",
        "programs",
        "status",
        "cycle_count",
        "installed_on",
        "created_at",
    ),
    "maintenance_schedules": (
        "id",
        "machine_id",
        "name",
        "interval_days",
        "interval_cycles",
        "last_done_on",
        "last_cycle_count",
        "next_due_on",
        "created_at",
    ),
    "maintenance_events": (
        "id",
        "machine_id",
        "schedule_id",
        "kind",
        "started_at",
        "ended_at",
        "downtime_minutes",
        "cost_cents",
        "notes",
        "actor",
        "created_at",
    ),
    "customer_sites": (
        "id",
        "customer_id",
        "code",
        "name",
        "address",
        "access_notes",
        "window_start",
        "window_end",
        "latitude",
        "longitude",
        "status",
        "created_at",
    ),
    "contacts": (
        "id",
        "customer_id",
        "site_id",
        "name",
        "role",
        "email",
        "phone",
        "is_primary",
        "status",
        "created_at",
    ),
    "contracts": (
        "id",
        "code",
        "customer_id",
        "site_id",
        "plant_id",
        "starts_on",
        "ends_on",
        "status",
        "delivery_weekdays",
        "minimum_charge_cents",
        "created_at",
    ),
    "contract_lines": ("contract_id", "item_id", "par_level", "rental_cents"),
    "rate_cards": ("id", "code", "name", "status", "created_at"),
    "rate_card_lines": ("card_id", "item_id", "min_quantity", "rental_cents"),
    "contract_rate_cards": (
        "contract_id",
        "rate_card_id",
        "effective_from",
        "effective_to",
        "note",
        "created_at",
    ),
    "vehicles": (
        "id",
        "code",
        "name",
        "registration",
        "capacity_grams",
        "capacity_pieces",
        "status",
        "created_at",
    ),
    "stock_balances": ("item_id", "location", "customer_id", "plant_id", "quantity"),
}

TABLES.update(export_spec_operations.TABLES)
TABLES.update(export_spec_people.TABLES)
TABLES.update(export_spec_purchasing.TABLES)
TABLES.update(export_spec_commercial.TABLES)
TABLES.update(export_spec_telemetry.TABLES)
TABLES.update(export_spec_pieces.TABLES)
TABLES.update(export_spec_customer.TABLES)
TABLES.update(export_spec_finance.TABLES)
TABLES.update(export_spec_sustainability.TABLES)
TABLES.update(export_spec_access.TABLES)
TABLES.update(export_spec_workflow.TABLES)
TABLES.update(export_spec_simulation.TABLES)
TABLES.update(export_spec_dataplat.TABLES)
TABLES.update(export_spec_logistics.TABLES)
TABLES.update(export_spec_resilience.TABLES)
TABLES.update(export_spec_tenancy.TABLES)
TABLES.update(export_spec_sourcing.TABLES)
TABLES.update(export_spec_production.TABLES)
TABLES.update(export_spec_success.TABLES)
TABLES.update(export_spec_risk.TABLES)
TABLES.update(export_spec_analytics.TABLES)
TABLES.update(export_spec_textile.TABLES)
TABLES.update(export_spec_energy.TABLES)
TABLES.update(export_spec_workforce.TABLES)
TABLES.update(export_spec_tenders.TABLES)
TABLES.update(export_spec_platform.TABLES)
TABLES.update(export_spec_healthcare.TABLES)
TABLES.update(export_spec_hospitality.TABLES)
TABLES.update(export_spec_workwear.TABLES)
TABLES.update(export_spec_supply.TABLES)
TABLES.update(export_spec_finance2.TABLES)
TABLES.update(export_spec_foodbev.TABLES)
TABLES.update(export_spec_careedu.TABLES)
TABLES.update(export_spec_franchise.TABLES)
TABLES.update(export_spec_esg.TABLES)
TABLES.update(export_spec_maritime.TABLES)
TABLES.update(export_spec_events.TABLES)
TABLES.update(export_spec_intl.TABLES)
TABLES.update(export_spec_portal.TABLES)
TABLES.update(export_spec_defence.TABLES)
TABLES.update(export_spec_retail.TABLES)
TABLES.update(export_spec_smartplant.TABLES)
TABLES.update(export_spec_market.TABLES)
TABLES.update(export_spec_construction.TABLES)
TABLES.update(export_spec_pharma.TABLES)
TABLES.update(export_spec_efleet.TABLES)
TABLES.update(export_spec_capital.TABLES)
TABLES.update(export_spec_agri.TABLES)
TABLES.update(export_spec_depot.TABLES)
TABLES.update(export_spec_civic.TABLES)
TABLES.update(export_spec_spc.TABLES)
TABLES.update(export_spec_leisure.TABLES)
TABLES.update(export_spec_factory.TABLES)
TABLES.update(export_spec_people2.TABLES)
TABLES.update(export_spec_warehouse.TABLES)
TABLES.update(export_spec_stay.TABLES)
TABLES.update(export_spec_clinic.TABLES)
TABLES.update(export_spec_flow.TABLES)
TABLES.update(export_spec_biddesk.TABLES)
TABLES.update(export_spec_campus.TABLES)
TABLES.update(export_spec_attire.TABLES)
TABLES.update(export_spec_circular.TABLES)
TABLES.update(export_spec_addons.TABLES)
TABLES.update(
    {
        "audit_log": ("id", "actor", "action", "entity", "entity_id", "detail", "created_at"),
    }
)
EXPORT_FORMAT = "linenloop-export"
EXPORT_VERSION = 73
