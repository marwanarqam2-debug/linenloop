"""Schema migrations: append-only, contiguity-checked, applied atomically.

Each migration is ``(version, sql)`` with versions contiguous from 1.
Never edit a shipped migration: databases in the field have already run
it, so corrections arrive as the next version. ``db.Database.migrate``
applies each pending migration in its own transaction, splitting the
script with ``sqlite3.complete_statement`` so semicolons inside comments
or strings cannot truncate a statement.
"""

from __future__ import annotations

from linenloop.migrations_access import ACCESS_MIGRATIONS
from linenloop.migrations_addons import ADDONS_MIGRATIONS
from linenloop.migrations_agri import AGRI_MIGRATIONS
from linenloop.migrations_analytics import ANALYTICS_MIGRATIONS
from linenloop.migrations_attire import ATTIRE_MIGRATIONS
from linenloop.migrations_biddesk import BIDDESK_MIGRATIONS
from linenloop.migrations_campus import CAMPUS_MIGRATIONS
from linenloop.migrations_capital import CAPITAL_MIGRATIONS
from linenloop.migrations_careedu import CAREEDU_MIGRATIONS
from linenloop.migrations_circular import CIRCULAR_MIGRATIONS
from linenloop.migrations_civic import CIVIC_MIGRATIONS
from linenloop.migrations_clinic import CLINIC_MIGRATIONS
from linenloop.migrations_commercial import COMMERCIAL_MIGRATIONS
from linenloop.migrations_construction import CONSTRUCTION_MIGRATIONS
from linenloop.migrations_customer import CUSTOMER_MIGRATIONS
from linenloop.migrations_dataplat import DATAPLAT_MIGRATIONS
from linenloop.migrations_defence import DEFENCE_MIGRATIONS
from linenloop.migrations_depot import DEPOT_MIGRATIONS
from linenloop.migrations_early import EARLY_MIGRATIONS
from linenloop.migrations_efleet import EFLEET_MIGRATIONS
from linenloop.migrations_energy import ENERGY_MIGRATIONS
from linenloop.migrations_esg import ESG_MIGRATIONS
from linenloop.migrations_events import EVENTS_MIGRATIONS
from linenloop.migrations_factory import FACTORY_MIGRATIONS
from linenloop.migrations_finance import FINANCE_MIGRATIONS
from linenloop.migrations_finance2 import FINANCE2_MIGRATIONS
from linenloop.migrations_flow import FLOW_MIGRATIONS
from linenloop.migrations_foodbev import FOODBEV_MIGRATIONS
from linenloop.migrations_franchise import FRANCHISE_MIGRATIONS
from linenloop.migrations_healthcare import HEALTHCARE_MIGRATIONS
from linenloop.migrations_hospitality import HOSPITALITY_MIGRATIONS
from linenloop.migrations_intl import INTL_MIGRATIONS
from linenloop.migrations_late import LATER_MIGRATIONS
from linenloop.migrations_leisure import LEISURE_MIGRATIONS
from linenloop.migrations_logistics import LOGISTICS_MIGRATIONS
from linenloop.migrations_maritime import MARITIME_MIGRATIONS
from linenloop.migrations_market import MARKET_MIGRATIONS
from linenloop.migrations_people import PEOPLE_MIGRATIONS
from linenloop.migrations_people2 import PEOPLE2_MIGRATIONS
from linenloop.migrations_perf import PERF_MIGRATIONS
from linenloop.migrations_pharma import PHARMA_MIGRATIONS
from linenloop.migrations_pieces import PIECE_MIGRATIONS
from linenloop.migrations_platform import PLATFORM_MIGRATIONS
from linenloop.migrations_portal import PORTAL_MIGRATIONS
from linenloop.migrations_production import PRODUCTION_MIGRATIONS
from linenloop.migrations_purchasing import PURCHASING_MIGRATIONS
from linenloop.migrations_resilience import RESILIENCE_MIGRATIONS
from linenloop.migrations_retail import RETAIL_MIGRATIONS
from linenloop.migrations_risk import RISK_MIGRATIONS
from linenloop.migrations_simulation import SIMULATION_MIGRATIONS
from linenloop.migrations_smartplant import SMARTPLANT_MIGRATIONS
from linenloop.migrations_sourcing import SOURCING_MIGRATIONS
from linenloop.migrations_spc import SPC_MIGRATIONS
from linenloop.migrations_stay import STAY_MIGRATIONS
from linenloop.migrations_success import SUCCESS_MIGRATIONS
from linenloop.migrations_supply import SUPPLY_MIGRATIONS
from linenloop.migrations_sustainability import SUSTAINABILITY_MIGRATIONS
from linenloop.migrations_telemetry import TELEMETRY_MIGRATIONS
from linenloop.migrations_tenancy import TENANCY_MIGRATIONS
from linenloop.migrations_tenders import TENDERS_MIGRATIONS
from linenloop.migrations_textile import TEXTILE_MIGRATIONS
from linenloop.migrations_warehouse import WAREHOUSE_MIGRATIONS
from linenloop.migrations_workflow import WORKFLOW_MIGRATIONS
from linenloop.migrations_workforce import WORKFORCE_MIGRATIONS
from linenloop.migrations_workwear import WORKWEAR_MIGRATIONS

MIGRATIONS: tuple[tuple[int, str], ...] = (
    EARLY_MIGRATIONS
    + LATER_MIGRATIONS
    + PEOPLE_MIGRATIONS
    + PURCHASING_MIGRATIONS
    + COMMERCIAL_MIGRATIONS
    + TELEMETRY_MIGRATIONS
    + PIECE_MIGRATIONS
    + CUSTOMER_MIGRATIONS
    + FINANCE_MIGRATIONS
    + SUSTAINABILITY_MIGRATIONS
    + ACCESS_MIGRATIONS
    + WORKFLOW_MIGRATIONS
    + SIMULATION_MIGRATIONS
    + DATAPLAT_MIGRATIONS
    + LOGISTICS_MIGRATIONS
    + RESILIENCE_MIGRATIONS
    + TENANCY_MIGRATIONS
    + SOURCING_MIGRATIONS
    + PRODUCTION_MIGRATIONS
    + SUCCESS_MIGRATIONS
    + RISK_MIGRATIONS
    + ANALYTICS_MIGRATIONS
    + TEXTILE_MIGRATIONS
    + ENERGY_MIGRATIONS
    + WORKFORCE_MIGRATIONS
    + TENDERS_MIGRATIONS
    + PLATFORM_MIGRATIONS
    + HEALTHCARE_MIGRATIONS
    + HOSPITALITY_MIGRATIONS
    + WORKWEAR_MIGRATIONS
    + SUPPLY_MIGRATIONS
    + FINANCE2_MIGRATIONS
    + FOODBEV_MIGRATIONS
    + CAREEDU_MIGRATIONS
    + FRANCHISE_MIGRATIONS
    + ESG_MIGRATIONS
    + MARITIME_MIGRATIONS
    + EVENTS_MIGRATIONS
    + PERF_MIGRATIONS
    + INTL_MIGRATIONS
    + PORTAL_MIGRATIONS
    + DEFENCE_MIGRATIONS
    + RETAIL_MIGRATIONS
    + SMARTPLANT_MIGRATIONS
    + MARKET_MIGRATIONS
    + CONSTRUCTION_MIGRATIONS
    + PHARMA_MIGRATIONS
    + EFLEET_MIGRATIONS
    + CAPITAL_MIGRATIONS
    + AGRI_MIGRATIONS
    + DEPOT_MIGRATIONS
    + CIVIC_MIGRATIONS
    + SPC_MIGRATIONS
    + LEISURE_MIGRATIONS
    + FACTORY_MIGRATIONS
    + PEOPLE2_MIGRATIONS
    + WAREHOUSE_MIGRATIONS
    + STAY_MIGRATIONS
    + CLINIC_MIGRATIONS
    + FLOW_MIGRATIONS
    + BIDDESK_MIGRATIONS
    + CAMPUS_MIGRATIONS
    + ATTIRE_MIGRATIONS
    + CIRCULAR_MIGRATIONS
    + ADDONS_MIGRATIONS
)
