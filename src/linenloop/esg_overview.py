"""ESG overview and monthly trend across the reporting surface.

The overview answers "where does ESG reporting stand for this
period?" in one place: the inventory by scope with its gaps named,
reports generated for the period, disclosure sign-off progress,
open assurance findings by severity, sealed evidence packs and
active targets with their latest on-track state. The trend breaks
the same inventory into calendar months so intensity movement is
visible without generating a report per month. Both read recorded
data only; neither stores anything.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.esg_common import parse_scopes, ratio_bps
from linenloop.esg_inventory import compute_inventory
from linenloop.esg_targets import list_targets, progress_report


def overview(
    db: Database, period_start: str, period_end: str, plant_code: str, scopes: str
) -> dict[str, Any]:
    parsed = parse_scopes(scopes)
    inventory = compute_inventory(db, period_start, period_end, plant_code, parsed)
    start, end = inventory["period_start"], inventory["period_end"]
    reports = db.query(
        "SELECT status, COUNT(*) AS n FROM esg_reports"
        " WHERE period_start >= ? AND period_end <= ? GROUP BY status",
        (start, end),
    )
    findings = db.query(
        "SELECT severity, COUNT(*) AS n FROM esg_assurance_findings"
        " WHERE status IN ('open', 'responded') GROUP BY severity"
    )
    packs = db.query_one(
        "SELECT COUNT(*) AS n FROM esg_evidence_packs p"
        " JOIN esg_reports r ON r.id = p.report_id"
        " WHERE p.status = 'sealed' AND r.period_start >= ? AND r.period_end <= ?",
        (start, end),
    )
    assessments = db.query_one(
        "SELECT COUNT(*) AS total,"
        " COALESCE(SUM(signoff_status = 'signed'), 0) AS signed"
        " FROM esg_disclosure_assessments a JOIN esg_reports r ON r.id = a.report_id"
        " WHERE r.period_start >= ? AND r.period_end <= ?",
        (start, end),
    )
    targets = []
    for target in list_targets(db, status="active", limit=10000):
        progress = progress_report(db, str(target["code"]))
        targets.append(
            {
                "code": target["code"],
                "base_year": int(target["base_year"]),
                "target_year": int(target["target_year"]),
                "reduction_bps": int(target["reduction_bps"]),
                "latest_on_track": progress["latest_on_track"],
            }
        )
    total = int(inventory["total_grams_milli"])
    return {
        "period_start": start,
        "period_end": end,
        "plant_code": inventory["plant_code"],
        "included_scopes": list(parsed),
        "scope1_grams_milli": inventory["scope1_grams_milli"],
        "scope2_grams_milli": inventory["scope2_grams_milli"],
        "scope3_grams_milli": inventory["scope3_grams_milli"],
        "total_grams_milli": total,
        "scope_shares_bps": {
            f"scope{scope}": ratio_bps(int(inventory[f"scope{scope}_grams_milli"]), total)
            for scope in (1, 2, 3)
        },
        "excluded_grams_milli": inventory["excluded_grams_milli"],
        "uncategorised_grams_milli": inventory["uncategorised_grams_milli"],
        "unfactored_kinds": inventory["unfactored_kinds"],
        "load_grams": inventory["load_grams"],
        "intensity_grams_milli_per_kg": inventory["intensity_grams_milli_per_kg"],
        "disposal_grams": inventory["disposal_grams"],
        "disposal_diversion_bps": inventory["disposal_diversion_bps"],
        "reports_by_status": {str(r["status"]): int(r["n"]) for r in reports},
        "open_findings_by_severity": {str(r["severity"]): int(r["n"]) for r in findings},
        "sealed_evidence_packs": int(packs["n"]) if packs else 0,
        "disclosure_assessments": int(assessments["total"]) if assessments else 0,
        "disclosure_signed": int(assessments["signed"]) if assessments else 0,
        "active_targets": targets,
        "complete": inventory["complete"],
    }


def monthly_trend(
    db: Database, period_start: str, period_end: str, plant_code: str, scopes: str
) -> dict[str, Any]:
    """Calendar-month inventory slices; partial edge months are labelled."""
    parsed = parse_scopes(scopes)
    start, end = v.parse_period(period_start, period_end)
    months: list[dict[str, Any]] = []
    cursor = start
    while cursor <= end:
        if cursor.month == 12:
            month_end = date(cursor.year, 12, 31)
        else:
            month_end = date(cursor.year, cursor.month + 1, 1) - timedelta(days=1)
        slice_end = min(month_end, end)
        inventory = compute_inventory(
            db, cursor.isoformat(), slice_end.isoformat(), plant_code, parsed
        )
        months.append(
            {
                "month": f"{cursor.year:04d}-{cursor.month:02d}",
                "period_start": cursor.isoformat(),
                "period_end": slice_end.isoformat(),
                "partial": cursor.day != 1 or slice_end != month_end,
                "total_grams_milli": inventory["total_grams_milli"],
                "scope1_grams_milli": inventory["scope1_grams_milli"],
                "scope2_grams_milli": inventory["scope2_grams_milli"],
                "scope3_grams_milli": inventory["scope3_grams_milli"],
                "load_grams": inventory["load_grams"],
                "intensity_grams_milli_per_kg": inventory["intensity_grams_milli_per_kg"],
                "unfactored_kinds": inventory["unfactored_kinds"],
                "uncategorised_grams_milli": inventory["uncategorised_grams_milli"],
            }
        )
        cursor = slice_end + timedelta(days=1)
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "plant_code": plant_code.strip(),
        "included_scopes": list(parsed),
        "months": months,
        "total_grams_milli": sum(int(m["total_grams_milli"]) for m in months),
    }


def assurance_summary(db: Database) -> dict[str, Any]:
    """Findings by severity and status, and disclosure sign-off totals."""
    findings = db.query(
        "SELECT severity, status, COUNT(*) AS n FROM esg_assurance_findings"
        " GROUP BY severity, status ORDER BY severity, status"
    )
    disclosure = db.query(
        "SELECT signoff_status, COUNT(*) AS n FROM esg_disclosure_assessments"
        " GROUP BY signoff_status ORDER BY signoff_status"
    )
    packs = db.query(
        "SELECT status, COUNT(*) AS n FROM esg_evidence_packs GROUP BY status ORDER BY status"
    )
    return {
        "findings": [
            {"severity": r["severity"], "status": r["status"], "count": int(r["n"])}
            for r in findings
        ],
        "open_major": sum(
            int(r["n"])
            for r in findings
            if r["severity"] == "major" and r["status"] in ("open", "responded")
        ),
        "disclosure_by_signoff": {str(r["signoff_status"]): int(r["n"]) for r in disclosure},
        "evidence_packs_by_status": {str(r["status"]): int(r["n"]) for r in packs},
    }


def pack_diff(db: Database, code: str, other_code: str) -> dict[str, Any]:
    """Manifest differences between two evidence packs.

    Compares item identity and hash: records only in one pack, and
    records whose hash moved between packs, are named -- the
    question a restatement raises about its predecessor's evidence.
    """
    from linenloop.esg_evidence import pack_items

    def keyed(pack_code: str) -> dict[tuple[str, int], Row]:
        return {
            (str(item["kind"]), int(item["reference_id"])): item
            for item in pack_items(db, pack_code)
        }

    left, right = keyed(code), keyed(other_code)

    def label(key: tuple[str, int], source: dict[tuple[str, int], Row]) -> str:
        return f"{key[0]}:{source[key]['reference_code'] or key[1]}"

    return {
        "from_code": code,
        "to_code": other_code,
        "only_in_from": [label(key, left) for key in sorted(left.keys() - right.keys())],
        "only_in_to": [label(key, right) for key in sorted(right.keys() - left.keys())],
        "hash_changed": [
            label(key, left)
            for key in sorted(left.keys() & right.keys())
            if left[key]["sha256"] != right[key]["sha256"]
        ],
        "identical": left.keys() == right.keys()
        and all(left[key]["sha256"] == right[key]["sha256"] for key in left),
    }


def target_milestones(db: Database) -> list[dict[str, Any]]:
    """Interim milestone for each active target: midpoint path value.

    Science-based targets are usually judged at interim milestones
    as well as the endpoint; the milestone here is the path value
    at the midpoint year (rounded down to a whole year), with the
    latest recorded progress beside it so slippage is visible
    before the target year arrives.
    """
    from linenloop.esg_common import path_value

    milestones: list[dict[str, Any]] = []
    for target in list_targets(db, status="active", limit=10000):
        base_year, target_year = int(target["base_year"]), int(target["target_year"])
        milestone_year = base_year + (target_year - base_year) // 2
        progress = progress_report(db, str(target["code"]))
        latest = progress["years"][-1] if progress["years"] else None
        milestones.append(
            {
                "code": target["code"],
                "base_year": base_year,
                "milestone_year": milestone_year,
                "milestone_grams_milli": path_value(
                    int(target["base_grams_milli"]),
                    int(target["target_grams_milli"]),
                    base_year,
                    target_year,
                    milestone_year,
                    str(target["pathway"]),
                ),
                "target_year": target_year,
                "target_grams_milli": int(target["target_grams_milli"]),
                "latest_year": latest["year"] if latest else None,
                "latest_actual_grams_milli": (latest["actual_grams_milli"] if latest else None),
                "latest_on_track": progress["latest_on_track"],
            }
        )
    return milestones
