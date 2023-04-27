"""Doctor checks for tenancy: isolation, orphans, stored settings.

An empty tenancy registry is healthy: tenancy is adopted gradually,
so no check here warns merely because nothing is assigned yet. The
checks fail only on states the domain refuses to write -- cross-tenant
references, members pointing at deleted entities, configuration rows
that no longer parse -- which therefore arrived by import or direct
edit and need an operator, not silence.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import check, count_check
from linenloop.tenancy_config_reports import validate_stored_config
from linenloop.tenancy_isolation import isolation_report


def tenancy_health_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    if "tenants" not in table_set:
        return checks
    if "tenant_members" in table_set:
        report = isolation_report(db)
        violations = int(report["violation_count"])
        checks.append(
            check(
                "tenancy_isolation",
                "ok" if violations == 0 else "fail",
                "no cross-tenant references"
                if violations == 0
                else f"{violations} cross-tenant reference(s); run tenant isolation",
            )
        )
        orphans = len(report["orphan_members"])
        checks.append(
            check(
                "tenancy_orphan_members",
                "ok" if orphans == 0 else "fail",
                "every tenant member names an existing entity"
                if orphans == 0
                else f"{orphans} tenant member(s) name a missing entity",
            )
        )
        count_check(
            db,
            checks,
            "tenancy_members_closed_tenant",
            "SELECT COUNT(*) AS n FROM tenant_members m"
            " JOIN tenants t ON t.id = m.tenant_id WHERE t.status = 'closed'",
            "no closed tenant still owns members",
            "{n} member(s) belong to a closed tenant",
        )
    if "tenant_config_values" in table_set:
        problems = validate_stored_config(db)
        checks.append(
            check(
                "tenancy_config_values",
                "ok" if not problems else "fail",
                "every stored config value parses against its declared key"
                if not problems
                else f"{len(problems)} stored config value(s) do not parse:"
                f" {problems[0]['key']} ({problems[0]['problem']})",
            )
        )
    if "tenant_flag_overrides" in table_set:
        count_check(
            db,
            checks,
            "tenancy_flag_overrides_retired",
            "SELECT COUNT(*) AS n FROM tenant_flag_overrides o"
            " JOIN feature_flags f ON f.id = o.flag_id WHERE f.status = 'retired'",
            "no retired flag still carries tenant overrides",
            "{n} override(s) pin a retired flag; clear them or accept the record",
            status="warn",
        )
    if "document_themes" in table_set:
        count_check(
            db,
            checks,
            "tenancy_themes_retired_assigned",
            "SELECT COUNT(*) AS n FROM tenants t"
            " JOIN document_themes th ON th.code = t.theme_code"
            " WHERE th.status = 'retired'",
            "no tenant is branded with a retired theme",
            "{n} tenant(s) use a retired theme",
        )
    if "locale_profiles" in table_set:
        count_check(
            db,
            checks,
            "tenancy_locales_retired_assigned",
            "SELECT COUNT(*) AS n FROM tenants t"
            " JOIN locale_profiles lp ON lp.code = t.locale_code"
            " WHERE lp.status = 'retired'",
            "no tenant uses a retired locale profile",
            "{n} tenant(s) use a retired locale profile",
        )
    return checks
