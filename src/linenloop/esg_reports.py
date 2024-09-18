"""Generated ESG reports, finalisation gates and restatements.

Generating a report snapshots the inventory for a definition and
period: scope totals, excluded and uncategorised grams beside the
total, unfactored kinds by name, load and intensity, and one line
per scope/category/kind/factor carrying the factor provenance.
Finalising is gated on the assurance surface around the report --
a sealed evidence pack, a signed-off disclosure checklist and no
open major findings -- because a final report that cannot show its
evidence is just a number. A restatement supersedes with a stated
reason; the superseded version stays readable, never overwritten.
"""

from __future__ import annotations

from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.esg_common import audit, create_row, get_row, insert_child, list_rows, stamp
from linenloop.esg_definitions import definition_plant_code, definition_scopes, get_definition
from linenloop.esg_inventory import compute_inventory
from linenloop.records import column_tuple

_SELECT = (
    "SELECT x.*, d.code AS definition_code, d.framework, d.boundary_approach,"
    " d.included_scopes, s.code AS supersedes_code FROM esg_reports x"
    " JOIN esg_report_definitions d ON d.id = x.definition_id"
    " LEFT JOIN esg_reports s ON s.id = x.supersedes_id"
)
STATUSES = ("draft", "final", "superseded")


def _shape(row: Row) -> Row:
    row["unfactored"] = [k for k in str(row["unfactored_kinds"]).split(",") if k]
    row["complete"] = not row["unfactored"] and int(row["uncategorised_grams_milli"]) == 0
    return row


def get_report(db: Database, code: str) -> Row:
    return _shape(get_row(db, _SELECT, code, "ESG report"))


def list_reports(
    db: Database, definition_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, STATUSES)
    rows = list_rows(
        db,
        _SELECT,
        "x.period_start, x.code",
        limit,
        ("d.code", definition_code),
        ("x.status", cleaned),
    )
    return [_shape(row) for row in rows]


def report_lines(db: Database, code: str) -> list[Row]:
    report = get_report(db, code)
    return db.query(
        "SELECT scope, category, utility_kind, quantity_milli, grams_milli,"
        " factor_grams_per_unit, factor_source, factor_effective_from,"
        " metering_rows, included FROM esg_report_lines WHERE report_id = ?"
        " ORDER BY scope, category, utility_kind, factor_effective_from",
        (report["id"],),
    )


def _insert_report(
    db: Database,
    actor: str,
    code: str,
    definition: Row,
    period_start: str,
    period_end: str,
    version: int,
    supersedes_id: int | None,
    reason: str,
) -> Row:
    inventory = compute_inventory(
        db,
        period_start,
        period_end,
        definition_plant_code(db, definition),
        definition_scopes(definition),
    )
    copied = column_tuple(
        "period_start period_end scope1_grams_milli scope2_grams_milli "
        "scope3_grams_milli total_grams_milli excluded_grams_milli "
        "uncategorised_grams_milli load_grams batches intensity_grams_milli_per_kg "
        "disposal_grams disposal_diversion_bps"
    )
    values: dict[str, object] = {key: inventory[key] for key in copied}
    values.update(
        code=code,
        definition_id=int(definition["id"]),
        version=version,
        status="draft",
        supersedes_id=supersedes_id,
        restatement_reason=reason,
        unfactored_kinds=",".join(inventory["unfactored_kinds"]),
        generated_by=actor,
        generated_at=stamp(),
    )
    detail = {
        "code": code,
        "definition": str(definition["code"]),
        "version": version,
        "total_grams_milli": inventory["total_grams_milli"],
    }
    report_id = create_row(db, actor, "esg_reports", "esg_report", "ESG report", values, detail)
    for line in inventory["lines"]:
        insert_child(db, "esg_report_lines", {"report_id": report_id, **line})
    return get_report(db, code)


@mutation
def generate_report(
    db: Database, actor: str, code: str, definition_code: str, period_start: str, period_end: str
) -> Row:
    """Generate version 1 for a definition and period.

    One version chain per definition and period: regenerating the
    same period is a restatement, so it goes through
    :func:`restate_report` with a reason rather than silently
    replacing the figures someone may already have read.
    """
    code = v.require_code(code, "report code")
    definition = get_definition(db, definition_code)
    if definition["status"] != "active":
        raise StateError(f"report definition {definition_code} is retired")
    start, end = v.parse_period(period_start, period_end)
    existing = db.query_one(
        "SELECT code, version FROM esg_reports WHERE definition_id = ?"
        " AND period_start = ? AND period_end = ? ORDER BY version DESC LIMIT 1",
        (definition["id"], start.isoformat(), end.isoformat()),
    )
    if existing:
        raise ConflictError(
            f"{definition_code} already has report {existing['code']} "
            f"(version {existing['version']}) for {start}..{end}; restate it instead"
        )
    return _insert_report(db, actor, code, definition, period_start, period_end, 1, None, "")


def finalisation_gaps(db: Database, report: Row) -> list[str]:
    """Named reasons a report cannot finalise yet; empty means it can."""
    gaps: list[str] = []
    if report["unfactored"]:
        gaps.append(f"unfactored kinds: {','.join(report['unfactored'])}")
    if int(report["uncategorised_grams_milli"]) > 0:
        gaps.append("uncategorised emissions present")
    sealed = db.query_one(
        "SELECT COUNT(*) AS n FROM esg_evidence_packs WHERE report_id = ? AND status = 'sealed'",
        (report["id"],),
    )
    if not sealed or int(sealed["n"]) == 0:
        gaps.append("no sealed evidence pack")
    items = db.query_one(
        "SELECT COUNT(*) AS n FROM esg_disclosure_items"
        " WHERE definition_id = ? AND status = 'active'",
        (report["definition_id"],),
    )
    if not items or int(items["n"]) == 0:
        gaps.append("no disclosure checklist defined")
    else:
        unsigned = db.query_one(
            "SELECT COUNT(*) AS n FROM esg_disclosure_items i"
            " LEFT JOIN esg_disclosure_assessments a"
            " ON a.item_id = i.id AND a.report_id = ?"
            " WHERE i.definition_id = ? AND i.status = 'active'"
            " AND (a.id IS NULL OR a.signoff_status <> 'signed')",
            (report["id"], report["definition_id"]),
        )
        if unsigned and int(unsigned["n"]) > 0:
            gaps.append(f"{unsigned['n']} disclosure item(s) not signed off")
    majors = db.query_one(
        "SELECT COUNT(*) AS n FROM esg_assurance_findings"
        " WHERE report_id = ? AND severity = 'major' AND status IN ('open', 'responded')",
        (report["id"],),
    )
    if majors and int(majors["n"]) > 0:
        gaps.append(f"{majors['n']} open major assurance finding(s)")
    return gaps


@mutation
def finalise_report(db: Database, actor: str, code: str, on: str) -> Row:
    report = get_report(db, code)
    if report["status"] != "draft":
        raise StateError(f"ESG report {code} is {report['status']}; only a draft finalises")
    gaps = finalisation_gaps(db, report)
    if gaps:
        raise ConflictError(f"ESG report {code} cannot finalise: {'; '.join(gaps)}")
    finalised_on = v.parse_date(on, "finalised date").isoformat()
    db.execute(
        "UPDATE esg_reports SET status = 'final', finalised_by = ?, finalised_on = ? WHERE id = ?",
        (actor, finalised_on, report["id"]),
    )
    audit(db, actor, "esg_report.finalise", "esg_report", int(report["id"]), {"code": code})
    return get_report(db, code)


@mutation
def restate_report(db: Database, actor: str, code: str, new_code: str, reason: str) -> Row:
    """Create the next version of a report, superseding the current one.

    The new version recomputes from the records as they now stand
    (corrected metering, a factor or mapping added since), states
    its reason, and leaves the superseded version untouched for
    comparison. Only the latest version can be restated.
    """
    reason = v.require_text(reason, "restatement reason", 1000)
    new_code = v.require_code(new_code, "report code")
    report = get_report(db, code)
    latest = db.query_one(
        "SELECT MAX(version) AS v FROM esg_reports WHERE definition_id = ?"
        " AND period_start = ? AND period_end = ?",
        (report["definition_id"], report["period_start"], report["period_end"]),
    )
    if latest is None or int(report["version"]) != int(latest["v"]):
        raise StateError(f"ESG report {code} is not the latest version; restate that instead")
    definition = get_definition(db, str(report["definition_code"]))
    created = _insert_report(
        db,
        actor,
        new_code,
        definition,
        str(report["period_start"]),
        str(report["period_end"]),
        int(report["version"]) + 1,
        int(report["id"]),
        reason,
    )
    db.execute("UPDATE esg_reports SET status = 'superseded' WHERE id = ?", (report["id"],))
    audit(
        db,
        actor,
        "esg_report.restate",
        "esg_report",
        int(created["id"]),
        {"code": new_code, "supersedes": code, "reason": reason},
    )
    return created


def compare_reports(db: Database, code: str, other_code: str) -> dict[str, Any]:
    """Version-to-version deltas per scope, exact milli-grams."""
    left, right = get_report(db, code), get_report(db, other_code)
    if left["definition_id"] != right["definition_id"] or (
        left["period_start"],
        left["period_end"],
    ) != (right["period_start"], right["period_end"]):
        raise ConflictError("only versions of one definition and period compare")
    fields = (
        "scope1_grams_milli",
        "scope2_grams_milli",
        "scope3_grams_milli",
        "total_grams_milli",
        "excluded_grams_milli",
        "uncategorised_grams_milli",
        "load_grams",
    )
    return {
        "from_code": code,
        "from_version": int(left["version"]),
        "to_code": other_code,
        "to_version": int(right["version"]),
        "deltas": {field: int(right[field]) - int(left[field]) for field in fields},
        "from_unfactored_kinds": left["unfactored"],
        "to_unfactored_kinds": right["unfactored"],
    }


def version_history(db: Database, code: str) -> list[Row]:
    """Full version chain for a report's definition and period."""
    report = get_report(db, code)
    rows = db.query(
        f"{_SELECT} WHERE x.definition_id = ? AND x.period_start = ?"
        " AND x.period_end = ? ORDER BY x.version",
        (report["definition_id"], report["period_start"], report["period_end"]),
    )
    return [_shape(row) for row in rows]
