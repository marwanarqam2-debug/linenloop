"""International compliance reports and the live overview.

A compliance report snapshots one period (optionally one destination
country, or explicitly ``ALL``): transfers shipped in the period by
destination country, declared value and duty in USD cents, transfers
held or rejected at customs, declared transfers still missing a live
customs declaration, and the count of template/language pairs whose
approved coverage is incomplete. Per-country lines sum to the report
totals exactly -- the report reconciles or it does not finalise.
Finalisation is segregated from generation.

The overview computes the same figures live and names its gaps;
draft and cancelled transfers are excluded from the money totals
(they never crossed a border) and counted separately so the
exclusion is visible.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError
from linenloop.intl_common import audit, create_row, get_row, insert_line, list_rows, stamp
from linenloop.intl_countries import get_country
from linenloop.intl_translations import completeness
from linenloop.records import check_transition

_SELECT = (
    "SELECT x.*, c.code AS country_code FROM intl_compliance_reports x"
    " LEFT JOIN intl_countries c ON c.id = x.country_id"
)
STATUSES = ("draft", "finalised")
_TRANSITIONS = {"draft": ("finalised",), "finalised": ()}
# Transfers that have crossed (or are crossing) a border: priced and
# not cancelled. Drafts are unpriced; cancelled never shipped.
_COUNTED = ("declared", "in_transit", "customs_hold", "cleared", "received", "rejected")


def _country_scope(db: Database, country_code: str) -> tuple[int | None, str]:
    cleaned = country_code.strip()
    if cleaned == "ALL":
        return None, "ALL"
    if not cleaned:
        raise StateError("country must be a country code or ALL")
    country = get_country(db, cleaned)
    return int(country["id"]), cleaned


def _incomplete_language_pairs(db: Database) -> list[dict[str, object]]:
    templates = db.query("SELECT code FROM intl_templates WHERE status = 'active' ORDER BY code")
    languages = db.query("SELECT code FROM intl_languages WHERE status = 'active' ORDER BY code")
    gaps: list[dict[str, object]] = []
    for template in templates:
        for language in languages:
            result = completeness(db, str(template["code"]), str(language["code"]))
            if not result["complete"]:
                gaps.append(
                    {
                        "template_code": template["code"],
                        "language_code": language["code"],
                        "completeness_bps": result["completeness_bps"],
                        "missing_keys": result["missing_keys"],
                        "unapproved_keys": result["unapproved_keys"],
                    }
                )
    return gaps


def _period_figures(
    db: Database, period_start: str, period_end: str, country_id: int | None
) -> tuple[list[Row], dict[str, int]]:
    start, end = v.parse_period(period_start, period_end)
    marks = ", ".join("?" for _ in _COUNTED)
    lines = db.query(
        "SELECT t.dest_country_id AS country_id, c.code AS country_code,"  # noqa: S608
        " COUNT(*) AS transfers, SUM(t.declared_cents) AS declared_cents,"
        " SUM(t.duty_cents) AS duty_cents,"
        " SUM(CASE WHEN t.status = 'customs_hold' THEN 1 ELSE 0 END) AS held,"
        " SUM(CASE WHEN t.status = 'rejected' THEN 1 ELSE 0 END) AS rejected,"
        " SUM(CASE WHEN NOT EXISTS (SELECT 1 FROM intl_customs_declarations d"
        "   WHERE d.transfer_id = t.id AND d.status <> 'rejected')"
        "   THEN 1 ELSE 0 END) AS missing_declarations"
        " FROM intl_transfers t JOIN intl_countries c ON c.id = t.dest_country_id"
        f" WHERE t.status IN ({marks}) AND t.ship_on BETWEEN ? AND ?"
        " AND (? IS NULL OR t.dest_country_id = ?)"
        " GROUP BY t.dest_country_id, c.code ORDER BY c.code",
        (*_COUNTED, start.isoformat(), end.isoformat(), country_id, country_id),
    )
    totals = {
        key: sum(int(line[key]) for line in lines)
        for key in (
            "transfers",
            "declared_cents",
            "duty_cents",
            "held",
            "rejected",
            "missing_declarations",
        )
    }
    return lines, totals


def overview(
    db: Database, period_start: str, period_end: str, country_code: str
) -> dict[str, object]:
    """Live compliance picture for a period; gaps make it incomplete."""
    country_id, scope = _country_scope(db, country_code)
    lines, totals = _period_figures(db, period_start, period_end, country_id)
    start, end = v.parse_period(period_start, period_end)
    excluded = db.query_one(
        "SELECT SUM(CASE WHEN status = 'draft' THEN 1 ELSE 0 END) AS drafts,"
        " SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END) AS cancelled"
        " FROM intl_transfers WHERE ship_on BETWEEN ? AND ?"
        " AND (? IS NULL OR dest_country_id = ?)",
        (start.isoformat(), end.isoformat(), country_id, country_id),
    )
    gaps = _incomplete_language_pairs(db)
    complete = totals["missing_declarations"] == 0 and totals["held"] == 0 and not gaps
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "country_code": scope,
        **totals,
        "draft_transfers_excluded": int(excluded["drafts"] or 0) if excluded else 0,
        "cancelled_transfers_excluded": (int(excluded["cancelled"] or 0) if excluded else 0),
        "incomplete_languages": len(gaps),
        "language_gaps": gaps,
        "by_country": lines,
        "complete": complete,
    }


@mutation
def generate_report(
    db: Database,
    actor: str,
    code: str,
    period_start: str,
    period_end: str,
    country_code: str,
) -> Row:
    code = v.require_code(code, "report code")
    country_id, scope = _country_scope(db, country_code)
    start, end = v.parse_period(period_start, period_end)
    lines, totals = _period_figures(db, period_start, period_end, country_id)
    gaps = _incomplete_language_pairs(db)
    report_id = create_row(
        db,
        actor,
        "intl_compliance_reports",
        "intl_report",
        "compliance report",
        {
            "code": code,
            "period_start": start.isoformat(),
            "period_end": end.isoformat(),
            "country_id": country_id,
            "status": "draft",
            "transfers": totals["transfers"],
            "declared_cents": totals["declared_cents"],
            "duty_cents": totals["duty_cents"],
            "held": totals["held"],
            "rejected": totals["rejected"],
            "missing_declarations": totals["missing_declarations"],
            "incomplete_languages": len(gaps),
            "generated_by": actor,
            "generated_at": stamp(),
        },
        {"code": code, "country": scope, "transfers": totals["transfers"]},
    )
    for line in lines:
        insert_line(
            db,
            "intl_compliance_lines",
            {
                "report_id": report_id,
                "country_id": int(line["country_id"]),
                "transfers": int(line["transfers"]),
                "declared_cents": int(line["declared_cents"]),
                "duty_cents": int(line["duty_cents"]),
                "held": int(line["held"]),
                "missing_declarations": int(line["missing_declarations"]),
            },
        )
    return get_report(db, code)


def get_report(db: Database, code: str) -> Row:
    row = get_row(db, _SELECT, code, "compliance report")
    row["country_code"] = row["country_code"] or "ALL"
    row["lines"] = db.query(
        "SELECT l.*, c.code AS country_code FROM intl_compliance_lines l"
        " JOIN intl_countries c ON c.id = l.country_id"
        " WHERE l.report_id = ? ORDER BY c.code",
        (row["id"],),
    )
    row["reconciled"] = all(
        sum(int(line[key]) for line in row["lines"]) == int(row[key])
        for key in ("transfers", "declared_cents", "duty_cents", "held", "missing_declarations")
    )
    row["complete"] = bool(
        row["reconciled"]
        and int(row["missing_declarations"]) == 0
        and int(row["held"]) == 0
        and int(row["incomplete_languages"]) == 0
    )
    return row


def list_reports(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, STATUSES)
    rows = list_rows(db, _SELECT, "x.period_start, x.code", limit, ("x.status", cleaned))
    for row in rows:
        row["country_code"] = row["country_code"] or "ALL"
    return rows


@mutation
def finalise_report(db: Database, actor: str, code: str, on: str) -> Row:
    row = get_report(db, code)
    check_transition(str(row["status"]), "finalised", _TRANSITIONS, "compliance report", code)
    if actor == row["generated_by"]:
        raise StateError(
            f"report {code} was generated by {actor}; finalisation needs a different actor"
        )
    if not row["reconciled"]:
        raise StateError(f"report {code} does not reconcile to its country lines")
    when = v.parse_date(on, "finalisation date")
    db.execute(
        "UPDATE intl_compliance_reports SET status = 'finalised',"
        " finalised_by = ?, finalised_on = ? WHERE id = ?",
        (actor, when.isoformat(), row["id"]),
    )
    audit(db, actor, "intl_report.finalise", "intl_report", int(row["id"]), {"code": code})
    return get_report(db, code)
