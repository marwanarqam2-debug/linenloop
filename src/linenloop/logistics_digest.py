"""Logistics digest: one readiness view across the round-S subsystems.

Each subsystem already reports its own exceptions; an operations
manager starting a shift should not have to run eight reports and
mentally merge them. The digest folds maintenance due work, fuel
anomalies, driver-hours violations, proof-of-delivery coverage,
carrier settlement, territory coverage and open route exceptions
into findings with severities, plus a readiness score in basis
points so the trend is visible day to day.

The score is deliberately simple and documented here rather than
tuned: every critical finding costs 500 bps, every warning 100 bps,
floored at zero. It is a triage signal, not a KPI -- the findings
list is the substance, and each finding names the report that
explains it.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from linenloop import (
    carrier_assignments,
    driver_hours_reports,
    fuel,
    proof_of_delivery,
    rerouting,
    territories,
    vehicle_maintenance,
)
from linenloop import validation as v
from linenloop.db import Database

CRITICAL_PENALTY_BPS = 500
WARNING_PENALTY_BPS = 100
IMBALANCE_WARNING_BPS = 2000


def _finding(severity: str, area: str, message: str, report: str) -> dict[str, Any]:
    return {"severity": severity, "area": area, "message": message, "report": report}


def _maintenance(db: Database, as_of: str, findings: list[dict[str, Any]]) -> dict[str, Any]:
    rows = vehicle_maintenance.due_report(db, as_of)
    counts = Counter(str(row["status"]) for row in rows)
    active_overdue = [row for row in rows if row["active_overdue"]]
    for row in active_overdue:
        findings.append(
            _finding(
                "critical",
                "maintenance",
                f"{row['vehicle_code']} is in service past its {row['kind']} due point",
                "vehicle-service due",
            )
        )
    if counts["no_baseline"]:
        findings.append(
            _finding(
                "warning",
                "maintenance",
                f"{counts['no_baseline']} service schedule(s) have no baseline to judge from",
                "vehicle-service due",
            )
        )
    return {
        "overdue": counts["overdue"],
        "due": counts["due"],
        "no_baseline": counts["no_baseline"],
        "active_overdue_vehicles": sorted({str(row["vehicle_code"]) for row in active_overdue}),
    }


def _fuel(db: Database, findings: list[dict[str, Any]]) -> dict[str, Any]:
    flagged = fuel.anomalies(db)
    for row in flagged:
        findings.append(
            _finding(
                "warning",
                "fuel",
                f"{row['vehicle_code']} burned {row['excess_bps']} bps over its median"
                f" on the segment ending {row['to_on']}",
                "fuel anomalies",
            )
        )
    return {"anomalies": len(flagged)}


def _drivers(db: Database, start: str, end: str, findings: list[dict[str, Any]]) -> dict[str, Any]:
    rows = driver_hours_reports.violations(db, start, end)
    by_rule = Counter(str(row["rule"]) for row in rows)
    for rule, count in sorted(by_rule.items()):
        findings.append(
            _finding(
                "critical",
                "driver-hours",
                f"{count} {rule} violation(s) in the period",
                "driver-hours violations",
            )
        )
    return {"violations": len(rows), "by_rule": dict(sorted(by_rule.items()))}


def _proof(db: Database, start: str, end: str, findings: list[dict[str, Any]]) -> dict[str, Any]:
    coverage = proof_of_delivery.coverage_report(db, start, end)
    missing = int(coverage["without_clean_pod"])
    if missing:
        findings.append(
            _finding(
                "warning",
                "proof-of-delivery",
                f"{missing} delivered load(s) lack a clean proof of delivery",
                "pod coverage",
            )
        )
    return {
        "delivered": coverage["delivered"],
        "with_clean_pod": coverage["with_clean_pod"],
        "without_clean_pod": missing,
        "coverage_bps": coverage["coverage_bps"],
    }


def _carriers(db: Database, start: str, end: str, findings: list[dict[str, Any]]) -> dict[str, Any]:
    settlement = carrier_assignments.settlement_report(db, start, end)
    unpaid = int(settlement["unpaid_cents"])
    if unpaid:
        findings.append(
            _finding(
                "warning",
                "carriers",
                f"{unpaid} cents of completed carrier work is unpaid",
                "carrier settlement",
            )
        )
    return {
        "quoted_cents": settlement["quoted_cents"],
        "actual_cents": settlement["actual_cents"],
        "unpaid_cents": unpaid,
        "paid_cents": settlement["paid_cents"],
    }


def _territories(db: Database, as_of: str, findings: list[dict[str, Any]]) -> dict[str, Any]:
    coverage = territories.coverage_report(db, as_of)
    balance = territories.workload_balance(db, as_of)
    unassigned = int(coverage["unassigned_site_count"])
    if unassigned:
        findings.append(
            _finding(
                "warning",
                "territories",
                f"{unassigned} site(s) belong to no territory",
                "territory unassigned",
            )
        )
    imbalance = int(balance["imbalance_bps"])
    if imbalance > IMBALANCE_WARNING_BPS:
        findings.append(
            _finding(
                "warning",
                "territories",
                f"territory workload imbalance is {imbalance} bps of the mean",
                "territory balance",
            )
        )
    return {"unassigned_sites": unassigned, "imbalance_bps": imbalance}


def _exceptions(db: Database, findings: list[dict[str, Any]]) -> dict[str, Any]:
    rows = rerouting.list_exceptions(db, status="open")
    if rows:
        findings.append(
            _finding(
                "critical",
                "rerouting",
                f"{len(rows)} route exception(s) are still open",
                "reroute exceptions",
            )
        )
    return {"open": len(rows)}


def digest(db: Database, as_of: str, period_start: str, period_end: str) -> dict[str, Any]:
    """Readiness digest as of a date over a reporting period.

    Point-in-time sections (maintenance, territories, exceptions)
    use ``as_of``; flow sections (violations, proof, settlement) use
    the period. Findings sort critical-first so the top of the list
    is what needs a decision before vehicles roll.
    """
    day = v.parse_date(as_of, "as-of date")
    start, end = v.parse_period(period_start, period_end)
    findings: list[dict[str, Any]] = []
    sections = {
        "maintenance": _maintenance(db, day.isoformat(), findings),
        "fuel": _fuel(db, findings),
        "driver_hours": _drivers(db, start.isoformat(), end.isoformat(), findings),
        "proof_of_delivery": _proof(db, start.isoformat(), end.isoformat(), findings),
        "carriers": _carriers(db, start.isoformat(), end.isoformat(), findings),
        "territories": _territories(db, day.isoformat(), findings),
        "route_exceptions": _exceptions(db, findings),
    }
    findings.sort(key=lambda row: (0 if row["severity"] == "critical" else 1, row["area"]))
    critical = sum(1 for row in findings if row["severity"] == "critical")
    warnings = len(findings) - critical
    readiness = max(
        0,
        10000 - critical * CRITICAL_PENALTY_BPS - warnings * WARNING_PENALTY_BPS,
    )
    return {
        "as_of": day.isoformat(),
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "readiness_bps": readiness,
        "critical_findings": critical,
        "warning_findings": warnings,
        "findings": findings,
        "sections": sections,
    }
