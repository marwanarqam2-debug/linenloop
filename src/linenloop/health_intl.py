"""Doctor checks for international operations.

Failures are broken invariants the domain enforces on write --
transfer totals that do not match their lines, line duty that does
not recompute from its snapshotted rate, declarations that no longer
match their transfer, overlapping assignments or tariffs for one
lane, approved translations reviewed by their own translator,
compliance reports whose country lines do not sum to the totals.
Warnings are states an operator should clear: transfers held at
customs, declared transfers missing a declaration, incomplete
language packs, draft compliance reports.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "intl_transfers",
        "intl_transfer_totals",
        "SELECT COUNT(*) AS n FROM intl_transfers t WHERE"
        " t.pieces <> COALESCE((SELECT SUM(quantity) FROM intl_transfer_lines l"
        "   WHERE l.transfer_id = t.id), 0)"
        " OR t.declared_cents <> COALESCE((SELECT SUM(declared_cents)"
        "   FROM intl_transfer_lines l WHERE l.transfer_id = t.id), 0)"
        " OR t.duty_cents <> COALESCE((SELECT SUM(duty_cents)"
        "   FROM intl_transfer_lines l WHERE l.transfer_id = t.id), 0)"
        " OR t.weight_grams <> COALESCE((SELECT SUM(weight_grams)"
        "   FROM intl_transfer_lines l WHERE l.transfer_id = t.id), 0)",
        "transfer totals match their lines",
        "{n} transfer(s) whose totals do not match their lines",
    ),
    fail(
        "intl_transfer_lines",
        "intl_line_declared_value",
        "SELECT COUNT(*) AS n FROM intl_transfer_lines"
        " WHERE declared_cents <> quantity * unit_value_cents OR quantity <= 0"
        " OR unit_value_cents <= 0",
        "line declared values are quantity x unit value",
        "{n} transfer line(s) whose declared value does not recompute",
    ),
    fail(
        "intl_transfer_lines",
        "intl_line_duty_arithmetic",
        # Duty recomputes from the snapshot: ad-valorem bps rounded
        # half up (amounts are non-negative) plus specific, floored
        # at the stated minimum.
        "SELECT COUNT(*) AS n FROM intl_transfer_lines l"
        " JOIN intl_transfers t ON t.id = l.transfer_id"
        " WHERE t.status <> 'draft' AND (l.tariff_rate_id IS NULL"
        " OR l.duty_cents <> MAX("
        "   (l.declared_cents * l.rate_bps + 5000) / 10000"
        "   + l.specific_cents_per_unit * l.quantity,"
        "   l.minimum_duty_cents))",
        "line duty recomputes from its snapshotted tariff",
        "{n} transfer line(s) whose duty does not recompute from its tariff snapshot",
    ),
    fail(
        "intl_customs_declarations",
        "intl_declaration_matches_transfer",
        "SELECT COUNT(*) AS n FROM intl_customs_declarations d"
        " JOIN intl_transfers t ON t.id = d.transfer_id"
        " WHERE d.declared_cents <> t.declared_cents"
        " OR d.duty_cents <> t.duty_cents"
        " OR d.lines_count <> (SELECT COUNT(*) FROM intl_transfer_lines l"
        "   WHERE l.transfer_id = t.id)",
        "declarations match their transfer totals",
        "{n} customs declaration(s) that no longer match their transfer",
    ),
    fail(
        "intl_customs_declarations",
        "intl_declaration_segregation",
        "SELECT COUNT(*) AS n FROM intl_customs_declarations"
        " WHERE status IN ('accepted', 'released')"
        " AND decided_by <> '' AND decided_by = filed_by",
        "declaration acceptance is segregated from filing",
        "{n} declaration(s) accepted or released by their own filer",
    ),
    fail(
        "intl_plant_assignments",
        "intl_assignment_overlaps",
        "SELECT COUNT(*) AS n FROM intl_plant_assignments a"
        " JOIN intl_plant_assignments b ON b.plant_id = a.plant_id"
        " AND b.role = a.role AND b.id > a.id"
        " WHERE a.effective_from <= CASE WHEN b.effective_to = ''"
        "   THEN '9999-12-31' ELSE b.effective_to END"
        " AND b.effective_from <= CASE WHEN a.effective_to = ''"
        "   THEN '9999-12-31' ELSE a.effective_to END",
        "plant assignments do not overlap per plant and role",
        "{n} overlapping plant assignment pair(s)",
    ),
    fail(
        "intl_tariff_rates",
        "intl_tariff_overlaps",
        "SELECT COUNT(*) AS n FROM intl_tariff_rates a"
        " JOIN intl_tariff_rates b"
        " ON b.origin_country_id = a.origin_country_id"
        " AND b.dest_country_id = a.dest_country_id"
        " AND b.commodity_id = a.commodity_id AND b.id > a.id"
        " WHERE a.status = 'active' AND b.status = 'active'"
        " AND a.effective_from <= CASE WHEN b.effective_to = ''"
        "   THEN '9999-12-31' ELSE b.effective_to END"
        " AND b.effective_from <= CASE WHEN a.effective_to = ''"
        "   THEN '9999-12-31' ELSE a.effective_to END",
        "tariff rates do not overlap per lane",
        "{n} overlapping tariff rate pair(s) on one lane",
    ),
    fail(
        "intl_transfers",
        "intl_transfer_lane",
        "SELECT COUNT(*) AS n FROM intl_transfers"
        " WHERE origin_country_id = dest_country_id"
        " OR origin_plant_id = dest_plant_id OR expected_on < ship_on",
        "transfers cross a border between two plants",
        "{n} transfer(s) that do not cross a border or ship after they are expected",
    ),
    fail(
        "intl_translations",
        "intl_translation_segregation",
        "SELECT COUNT(*) AS n FROM intl_translations"
        " WHERE status = 'approved' AND reviewed_by = translator",
        "translation approval is segregated from translation",
        "{n} approved translation(s) reviewed by their own translator",
    ),
    fail(
        "intl_compliance_reports",
        "intl_report_reconciliation",
        "SELECT COUNT(*) AS n FROM intl_compliance_reports r WHERE"
        " r.transfers <> COALESCE((SELECT SUM(transfers)"
        "   FROM intl_compliance_lines l WHERE l.report_id = r.id), 0)"
        " OR r.declared_cents <> COALESCE((SELECT SUM(declared_cents)"
        "   FROM intl_compliance_lines l WHERE l.report_id = r.id), 0)"
        " OR r.duty_cents <> COALESCE((SELECT SUM(duty_cents)"
        "   FROM intl_compliance_lines l WHERE l.report_id = r.id), 0)"
        " OR r.missing_declarations <> COALESCE("
        "   (SELECT SUM(missing_declarations) FROM intl_compliance_lines l"
        "   WHERE l.report_id = r.id), 0)",
        "compliance reports reconcile to their country lines",
        "{n} compliance report(s) that do not reconcile to their country lines",
    ),
    warn(
        "intl_transfers",
        "intl_transfers_held",
        "SELECT COUNT(*) AS n FROM intl_transfers WHERE status = 'customs_hold'",
        "no transfers held at customs",
        "{n} transfer(s) held at customs",
    ),
    warn(
        "intl_transfers",
        "intl_missing_declarations",
        "SELECT COUNT(*) AS n FROM intl_transfers t"
        " WHERE t.status IN ('declared', 'in_transit', 'customs_hold',"
        " 'cleared', 'received')"
        " AND NOT EXISTS (SELECT 1 FROM intl_customs_declarations d"
        "   WHERE d.transfer_id = t.id AND d.status <> 'rejected')",
        "every shipped transfer has a live customs declaration",
        "{n} transfer(s) without a live customs declaration",
    ),
    warn(
        "intl_translations",
        "intl_translations_unapproved",
        "SELECT COUNT(*) AS n FROM intl_translations WHERE status = 'draft'",
        "no draft translations awaiting approval",
        "{n} draft translation(s) awaiting approval",
    ),
    warn(
        "intl_compliance_reports",
        "intl_reports_draft",
        "SELECT COUNT(*) AS n FROM intl_compliance_reports WHERE status = 'draft'",
        "no compliance reports awaiting finalisation",
        "{n} draft compliance report(s) awaiting finalisation",
    ),
)


def intl_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
