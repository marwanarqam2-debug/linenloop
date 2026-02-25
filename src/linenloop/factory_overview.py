"""Factory readiness digest: what a plant manager asks each morning.

Counts active plants, lines and workers, garments issued and
overdue, ESD garments past their retest date (or never tested),
paint batches rejected or still unvalidated, repairs awaiting a
decision, charge runs still in draft and audits still open.
``ready`` is false exactly when an issue is overdue, an ESD
garment is past retest, or a charge run sits in draft -- the
states that mean the workwear system itself is behind, as opposed
to a rejected paint batch, which is the system working. Dates are
explicit; nothing reads the clock.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.factory_esd import esd_due
from linenloop.factory_issues import overdue_issues


def _count(db: Database, sql: str, params: tuple[object, ...] = ()) -> int:
    row = db.query_one(sql, params)
    return int(row["n"]) if row else 0


def factory_overview(db: Database, as_of: str) -> Row:
    day = v.parse_date(as_of, "as of date")
    overdue = overdue_issues(db, day.isoformat())
    esd_overdue = sum(1 for row in esd_due(db, day.isoformat(), within_days=0) if row["overdue"])
    draft_charges = _count(
        db, "SELECT COUNT(*) AS n FROM factory_charge_runs WHERE status = 'draft'"
    )
    return {
        "as_of": day.isoformat(),
        "active_plants": _count(
            db, "SELECT COUNT(*) AS n FROM factory_plants WHERE status = 'active'"
        ),
        "active_lines": _count(
            db, "SELECT COUNT(*) AS n FROM factory_lines WHERE status = 'active'"
        ),
        "active_programmes": _count(
            db, "SELECT COUNT(*) AS n FROM factory_programmes WHERE status = 'active'"
        ),
        "active_workers": _count(
            db, "SELECT COUNT(*) AS n FROM factory_workers WHERE status = 'active'"
        ),
        "garments_issued": _count(
            db, "SELECT COUNT(*) AS n FROM factory_issues WHERE status = 'issued'"
        ),
        "overdue_issues": len(overdue),
        "esd_overdue": esd_overdue,
        "paint_unvalidated": _count(
            db, "SELECT COUNT(*) AS n FROM factory_paint_batches WHERE status = 'recorded'"
        ),
        "paint_rejected": _count(
            db, "SELECT COUNT(*) AS n FROM factory_paint_batches WHERE status = 'rejected'"
        ),
        "quarantined_garments": _count(
            db, "SELECT COUNT(*) AS n FROM factory_garments WHERE status = 'quarantined'"
        ),
        "open_repairs": _count(
            db,
            "SELECT COUNT(*) AS n FROM factory_repairs WHERE status IN ('open', 'approved')",
        ),
        "draft_charge_runs": draft_charges,
        "open_audits": _count(
            db,
            "SELECT COUNT(*) AS n FROM factory_audits WHERE status IN ('planned', 'conducted')",
        ),
        "ready": not overdue and esd_overdue == 0 and draft_charges == 0,
    }
