"""Health and doctor checks: is this database safe to operate on?

``health`` is the cheap liveness probe a container healthcheck runs:
integrity plus schema version. ``doctor`` is the deeper audit an operator
runs when something feels wrong: foreign keys, negative stock, invoice
arithmetic, and record counts for every table. Both report each check
explicitly instead of collapsing to a bare pass/fail, and neither writes.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import SCHEMA_VERSION, Database
from linenloop.health_access import access_checks
from linenloop.health_addons import addons_checks
from linenloop.health_agri import agri_checks
from linenloop.health_analytics import analytics_health_checks
from linenloop.health_attire import attire_checks
from linenloop.health_biddesk import biddesk_checks
from linenloop.health_campus import campus_checks
from linenloop.health_capital import capital_checks
from linenloop.health_careedu import careedu_checks
from linenloop.health_circular import circular_checks
from linenloop.health_civic import civic_checks
from linenloop.health_clinic import clinic_checks
from linenloop.health_common import check as _check
from linenloop.health_construction import construction_checks
from linenloop.health_core import core_checks
from linenloop.health_customer import customer_checks
from linenloop.health_dataplat import dataplat_checks
from linenloop.health_defence import defence_checks
from linenloop.health_depot import depot_checks
from linenloop.health_efleet import efleet_checks
from linenloop.health_energy import energy_health_checks
from linenloop.health_esg import esg_checks
from linenloop.health_events import events_checks
from linenloop.health_factory import factory_checks
from linenloop.health_finance import finance_checks
from linenloop.health_finance2 import finance2_checks
from linenloop.health_flow import flow_checks
from linenloop.health_foodbev import foodbev_checks
from linenloop.health_franchise import franchise_checks
from linenloop.health_healthcare import healthcare_health_checks
from linenloop.health_hospitality import hospitality_health_checks
from linenloop.health_intl import intl_checks
from linenloop.health_leisure import leisure_checks
from linenloop.health_logistics import logistics_checks
from linenloop.health_maritime import maritime_checks
from linenloop.health_market import market_checks
from linenloop.health_people2 import people2_checks
from linenloop.health_pharma import pharma_checks
from linenloop.health_pieces import piece_checks
from linenloop.health_platform import platform_health_checks
from linenloop.health_portal import portal_checks
from linenloop.health_production import production_health_checks
from linenloop.health_resilience import resilience_health_checks
from linenloop.health_retail import retail_checks
from linenloop.health_risk import risk_health_checks
from linenloop.health_simulation import simulation_checks
from linenloop.health_smartplant import smartplant_checks
from linenloop.health_sourcing import sourcing_health_checks
from linenloop.health_spc import spc_checks
from linenloop.health_stay import stay_checks
from linenloop.health_success import success_health_checks
from linenloop.health_supply import supply_health_checks
from linenloop.health_sustainability import sustainability_checks
from linenloop.health_tenancy import tenancy_health_checks
from linenloop.health_tenders import tenders_health_checks
from linenloop.health_textile import textile_health_checks
from linenloop.health_warehouse import warehouse_checks
from linenloop.health_workflow import workflow_checks
from linenloop.health_workforce import workforce_health_checks
from linenloop.health_workwear import workwear_health_checks
from linenloop.resilience_common import schema_version, user_tables

LATEST_SCHEMA = SCHEMA_VERSION


def _integrity(db: Database) -> dict[str, Any]:
    row = db.query_one("PRAGMA integrity_check")
    result = str(next(iter(row.values()))) if row else "no result"
    return _check("integrity", "ok" if result == "ok" else "fail", result)


def _schema(db: Database) -> dict[str, Any]:
    version = schema_version(db)
    if version == 0:
        return _check("schema", "fail", "database is not initialised; run init")
    if version < LATEST_SCHEMA:
        return _check(
            "schema", "warn", f"schema version {version}, latest is {LATEST_SCHEMA}; run init"
        )
    if version > LATEST_SCHEMA:
        return _check(
            "schema",
            "fail",
            f"schema version {version} is newer than this build understands ({LATEST_SCHEMA})",
        )
    return _check("schema", "ok", f"schema version {version}")


def quick_health(db: Database) -> dict[str, Any]:
    """Liveness probe: integrity and schema, nothing expensive."""
    checks = [_integrity(db), _schema(db)]
    status = "ok" if all(check["status"] == "ok" for check in checks) else "fail"
    return {
        "status": status,
        "schema_version": schema_version(db),
        "checks": checks,
    }


def health_report(db: Database) -> dict[str, Any]:
    """Full doctor report: every check, counts, and an overall status."""
    tables = user_tables(db)
    table_set = set(tables)
    checks = [_integrity(db), _schema(db)]

    checks.extend(core_checks(db, table_set))

    checks.extend(piece_checks(db, table_set))
    checks.extend(customer_checks(db, table_set))
    checks.extend(finance_checks(db, table_set))
    checks.extend(sustainability_checks(db, table_set))
    checks.extend(access_checks(db, table_set))
    checks.extend(workflow_checks(db, table_set))
    checks.extend(simulation_checks(db, table_set))
    checks.extend(dataplat_checks(db, table_set))
    checks.extend(logistics_checks(db, table_set))
    checks.extend(resilience_health_checks(db, table_set))
    checks.extend(tenancy_health_checks(db, table_set))
    checks.extend(sourcing_health_checks(db, table_set))
    checks.extend(production_health_checks(db, table_set))
    checks.extend(success_health_checks(db, table_set))
    checks.extend(risk_health_checks(db, table_set))
    checks.extend(analytics_health_checks(db, table_set))
    checks.extend(textile_health_checks(db, table_set))
    checks.extend(energy_health_checks(db, table_set))
    checks.extend(workforce_health_checks(db, table_set))
    checks.extend(tenders_health_checks(db, table_set))
    checks.extend(platform_health_checks(db, table_set))
    checks.extend(healthcare_health_checks(db, table_set))
    checks.extend(hospitality_health_checks(db, table_set))
    checks.extend(workwear_health_checks(db, table_set))
    checks.extend(supply_health_checks(db, table_set))
    checks.extend(finance2_checks(db, table_set))
    checks.extend(foodbev_checks(db, table_set))
    checks.extend(careedu_checks(db, table_set))
    checks.extend(franchise_checks(db, table_set))
    checks.extend(esg_checks(db, table_set))
    checks.extend(maritime_checks(db, table_set))
    checks.extend(events_checks(db, table_set))
    checks.extend(intl_checks(db, table_set))
    checks.extend(portal_checks(db, table_set))
    checks.extend(defence_checks(db, table_set))
    checks.extend(retail_checks(db, table_set))
    checks.extend(smartplant_checks(db, table_set))
    checks.extend(market_checks(db, table_set))
    checks.extend(construction_checks(db, table_set))
    checks.extend(pharma_checks(db, table_set))
    checks.extend(efleet_checks(db, table_set))
    checks.extend(capital_checks(db, table_set))
    checks.extend(agri_checks(db, table_set))
    checks.extend(depot_checks(db, table_set))
    checks.extend(civic_checks(db, table_set))
    checks.extend(spc_checks(db, table_set))
    checks.extend(leisure_checks(db, table_set))
    checks.extend(factory_checks(db, table_set))
    checks.extend(people2_checks(db, table_set))
    checks.extend(warehouse_checks(db, table_set))
    checks.extend(stay_checks(db, table_set))
    checks.extend(clinic_checks(db, table_set))
    checks.extend(flow_checks(db, table_set))
    checks.extend(biddesk_checks(db, table_set))
    checks.extend(campus_checks(db, table_set))
    checks.extend(attire_checks(db, table_set))
    checks.extend(circular_checks(db, table_set))
    checks.extend(addons_checks(db, table_set))

    # One UNION ALL instead of a query per table (500+ round trips).
    # Table names come from sqlite_master, never from user input, and
    # are quoted as identifiers regardless.
    counts: dict[str, int] = {}
    # Chunked: SQLite caps compound SELECT terms (500 by default).
    for start in range(0, len(tables), 100):
        union = " UNION ALL ".join(
            f"SELECT '{table}' AS name, COUNT(*) AS n FROM \"{table}\""  # noqa: S608
            for table in tables[start : start + 100]
        )
        counts.update({str(row["name"]): int(row["n"]) for row in db.query(union)})

    if any(check["status"] == "fail" for check in checks):
        status = "fail"
    elif any(check["status"] == "warn" for check in checks):
        status = "warn"
    else:
        status = "ok"
    return {
        "status": status,
        "schema_version": schema_version(db),
        "checks": checks,
        "counts": counts,
    }
