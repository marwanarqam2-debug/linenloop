"""Clinic compliance checks: expiry, decon SLA, pars, uniform cycles.

An evaluation ledgers one check for one site at one explicit
moment, scoped to all four concerns or one of them, with a finding
row per breach: sterile packs expired or expiring inside a week,
quarantine cases past their decontamination deadline, par lines
below their floor, wearers past their uniform cycle. The verdict
is ``pass`` exactly when there are no findings, and the category
counts on the header are the finding counts -- the check is the
record an inspector reads, so it never summarises what it did not
find. Findings name synthetic or entity codes only.
"""

from __future__ import annotations

from typing import cast

from linenloop import validation as v
from linenloop.clinic_common import insert_child_row, parse_moment_text, stamp
from linenloop.clinic_packs import expiring_packs
from linenloop.clinic_programmes import par_shortfalls
from linenloop.clinic_quarantine import overdue_quarantines
from linenloop.clinic_sites import get_site
from linenloop.clinic_wearers import due_wearers
from linenloop.db import Database, Row, mutation
from linenloop.records import create_coded, fetch_coded_row, list_select

COMPLIANCE_SCOPES = ("all", "sterile", "decon", "par", "uniforms")
_CHECK_SELECT = (
    "SELECT x.*, s.code AS site_code FROM clinic_compliance_checks x"
    " JOIN clinic_sites s ON s.id = x.site_id"
)


@mutation
def evaluate_compliance(
    db: Database,
    actor: str,
    code: str,
    site_code: str,
    checked_at: str,
    scope: str = "all",
) -> Row:
    code = v.require_code(code, "compliance check code")
    site = get_site(db, site_code)
    chosen = v.require_choice(scope, COMPLIANCE_SCOPES, "compliance scope")
    moment, moment_text = parse_moment_text(checked_at, "checked moment")
    day = moment.date().isoformat()
    findings: list[tuple[str, str, str, str]] = []
    counts = {
        "expired_pack_count": 0,
        "overdue_quarantine_count": 0,
        "par_shortfall_count": 0,
        "due_wearer_count": 0,
    }
    if chosen in ("all", "sterile"):
        for pack in expiring_packs(db, day, 7, 10000):
            if pack["site_code"] != site_code:
                continue
            days_left = cast(int, pack["days_left"])
            if days_left < 0:
                counts["expired_pack_count"] += 1
                findings.append(
                    (
                        "sterile_expired",
                        str(pack["code"]),
                        "high",
                        f"pack expired {-days_left} day(s) ago, still {pack['status']}",
                    )
                )
            else:
                findings.append(
                    (
                        "sterile_expiring",
                        str(pack["code"]),
                        "medium",
                        f"pack expires in {days_left} day(s)",
                    )
                )
    if chosen in ("all", "decon"):
        for case in overdue_quarantines(db, moment_text, 10000):
            if case["site_code"] != site_code:
                continue
            counts["overdue_quarantine_count"] += 1
            findings.append(
                (
                    "decon_overdue",
                    str(case["code"]),
                    "high",
                    f"{case['qty']} flagged piece(s) {case['hours_overdue']} hour(s)"
                    " past the decon deadline",
                )
            )
    if chosen in ("all", "par"):
        for shortfall in par_shortfalls(db, site_code, 10000):
            counts["par_shortfall_count"] += 1
            findings.append(
                (
                    "par_shortfall",
                    str(shortfall["unit_code"]),
                    "medium",
                    f"{shortfall['item_kind']} outstanding {shortfall['outstanding_qty']}"
                    f" below floor {shortfall['min_qty']}"
                    f" (programme {shortfall['programme_code']})",
                )
            )
    if chosen in ("all", "uniforms"):
        for wearer in due_wearers(db, day, site_code, 10000):
            counts["due_wearer_count"] += 1
            findings.append(
                (
                    "uniform_due",
                    str(wearer["code"]),
                    "low",
                    f"wearer {wearer['wearer_code']} due {wearer['due_on']},"
                    f" {wearer['days_overdue']} day(s) overdue",
                )
            )
    check_id = create_coded(
        db,
        actor,
        "clinic_compliance_checks",
        "clinic_compliance_check",
        "clinic compliance check",
        {
            "code": code,
            "site_id": site["id"],
            "scope": chosen,
            "checked_at": moment_text,
            "verdict": "pass" if not findings else "fail",
            "finding_count": len(findings),
            **counts,
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "site": site_code, "findings": len(findings)},
    )
    for kind, ref_code, severity, detail in findings:
        insert_child_row(
            db,
            "clinic_compliance_findings",
            {
                "check_id": check_id,
                "finding_kind": kind,
                "ref_code": ref_code,
                "severity": severity,
                "detail": detail,
            },
        )
    return get_compliance(db, code)


def get_compliance(db: Database, code: str) -> Row:
    check = fetch_coded_row(db, _CHECK_SELECT, code, "clinic compliance check")
    check["findings"] = db.query(
        "SELECT finding_kind, ref_code, severity, detail"
        " FROM clinic_compliance_findings WHERE check_id = ?"
        " ORDER BY severity, finding_kind, ref_code",
        (check["id"],),
    )
    return check


def list_compliance(
    db: Database, site_code: str | None = None, verdict: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, verdict, ("pass", "fail"))
    site = v.require_code(site_code, "site code") if site_code else None
    return list_select(
        db,
        _CHECK_SELECT,
        "x.checked_at, x.code",
        limit,
        ("s.code", site),
        ("x.verdict", cleaned),
    )
