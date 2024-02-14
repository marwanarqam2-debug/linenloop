"""Workwear leaves: PPE compliance reports and escalations.

Exit 1 is the negative answer here: a non-compliant wearer or
site, escalations still open after a sweep or in a listing.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import ppe_compliance, ppe_escalations
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg = c.required, c.integer
LIMIT = c.LIMIT_ARG


def _compliance(db: Database, a: Args) -> Result:
    row = ppe_compliance.wearer_compliance(db, a.wearer, a.as_of)
    return row, 0 if row["compliant"] else 1


def _site_compliance(db: Database, a: Args) -> Result:
    row = ppe_compliance.site_compliance(db, a.customer, a.as_of, site_code=a.site)
    return row, 1 if int(row["non_compliant_wearers"]) else 0


def _escalate(db: Database, a: Args) -> Result:
    row = ppe_escalations.escalate_non_compliance(
        db,
        c.actor_from(a),
        a.customer,
        a.as_of,
        a.grace_days,
        site_code=a.site,
        assigned_staff_code=a.assigned_staff,
    )
    return row, 1 if int(row["open_total"]) else 0


def _escalations(db: Database, a: Args) -> Result:
    rows = ppe_escalations.list_escalations(
        db, status=a.status, wearer_code=a.wearer, limit=a.limit
    )
    open_rows = [row for row in rows if row["status"] in ("open", "acknowledged")]
    return rows, 1 if open_rows else 0


def _escalation_decide(db: Database, a: Args) -> Result:
    return ppe_escalations.decide_escalation(
        db,
        c.actor_from(a),
        a.code,
        a.status,
        resolution=a.resolution or "",
        resolved_on=a.resolved_on,
    ), 0


def register(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "ppe-compliance": (
                "one wearer's PPE compliance (exit 1 when non-compliant)",
                _compliance,
                (req("--wearer"), req("--as-of")),
            ),
            "ppe-site-compliance": (
                "site PPE compliance roll-up (exit 1 when any non-compliant)",
                _site_compliance,
                (req("--customer"), req("--as-of"), "--site"),
            ),
            "ppe-escalate": (
                "open escalations for non-compliance (exit 1 when any open)",
                _escalate,
                (
                    req("--customer"),
                    req("--as-of"),
                    int_arg("--grace-days"),
                    "--site",
                    "--assigned-staff",
                ),
            ),
            "ppe-escalations": (
                "list PPE escalations (exit 1 when any open)",
                _escalations,
                ("--status", "--wearer", LIMIT),
            ),
            "ppe-escalation-decide": (
                "acknowledge, resolve or waive an escalation",
                _escalation_decide,
                ("code", req("--status"), "--resolution", "--resolved-on"),
            ),
        },
    )
