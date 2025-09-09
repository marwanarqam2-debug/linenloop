"""Construction command group: sites, crews, workwear, PPE.

Money flags are integer cents, named so (``--total-cents``), because
a site charge must be reproducible to the cent from the command
line. Exit 1 is the negative answer: exchanges overdue, a PPE
compliance report with non-compliant workers, an overview that is
not ready. Dates decisions depend on are explicit flags; nothing
reads the clock.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import construction_garments, construction_ppe, construction_sites
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.cli.construction_ops import register_ops
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
si, ga, pp = construction_sites, construction_garments, construction_ppe


def _site_add(db: Database, a: Args) -> Result:
    result = si.add_site(
        db,
        c.actor_from(a),
        a.code,
        a.customer,
        a.name,
        a.starts_on,
        plant_code=a.plant or "",
        phase=a.phase,
        soil_class=a.soil_class,
        exchange_cadence_days=a.exchange_cadence_days,
        ends_on=a.ends_on or "",
    )
    return result, 0


def _compliance(db: Database, a: Args) -> Result:
    result = pp.ppe_compliance(db, a.as_of, a.site or None)
    return result, 1 if result["noncompliant_count"] else 0


def register(groups: SubParsers) -> None:
    group = c.add_group(
        groups,
        "construction",
        "construction and trades: site workwear, hire, subcontractors, welfare, PPE",
    )
    c.register_table(
        group,
        {
            "site-add": (
                "draft a construction site workwear programme",
                _site_add,
                c.spec(
                    "code! customer! name! starts-on! plant ends-on",
                    "phase:default=structure soil-class:default=standard",
                    "exchange-cadence-days:int=7",
                ),
            ),
            "site-list": (
                "construction sites with crew headcount",
                call(si.list_sites, "status", "customer", "limit"),
                c.spec("status customer @limit"),
            ),
            "site-show": (
                "one construction site",
                call(si.get_site, "code"),
                c.spec("=code"),
            ),
            "site-activate": (
                "activate a draft or suspended site",
                lambda db, a: (si.set_site_status(db, c.actor_from(a), a.code, "active"), 0),
                c.spec("=code"),
            ),
            "site-complete": (
                "complete a site with no open garment issues",
                lambda db, a: (si.set_site_status(db, c.actor_from(a), a.code, "completed"), 0),
                c.spec("=code"),
            ),
            "crew-add": (
                "add a trade crew to a site",
                call(si.add_crew, "code", "site", "trade", "name", "headcount", actor=True),
                c.spec("code! site! trade! name! headcount:int!"),
            ),
            "crew-list": (
                "trade crews by site",
                call(si.list_crews, "site", "limit"),
                c.spec("site @limit"),
            ),
            "worker-add": (
                "register a worker code on a crew",
                call(
                    si.add_worker,
                    "code",
                    "crew",
                    "name",
                    actor=True,
                    kw={"garment_size": "garment_size", "ppe_profile": "ppe_profile"},
                ),
                c.spec("code! crew! name! garment-size ppe-profile:default=standard"),
            ),
            "worker-list": (
                "worker codes by crew",
                call(si.list_workers, "crew", "limit"),
                c.spec("crew @limit"),
            ),
            "garment-issue": (
                "issue garments to a worker code (soil class prices the wash)",
                call(
                    ga.issue_garments,
                    "code",
                    "worker",
                    "item",
                    "quantity",
                    "issued_on",
                    actor=True,
                    kw={"soil_class": "soil_class"},
                ),
                c.spec(
                    "code! worker! item! quantity:int! issued-on!",
                    "soil-class:default=",
                ),
            ),
            "garment-return": (
                "return issued garments, declaring any lost",
                call(
                    ga.return_garments,
                    "code",
                    "returned_on",
                    "returned_quantity",
                    actor=True,
                    kw={"lost_quantity": "lost_quantity"},
                ),
                c.spec("=code returned-on! returned-quantity:int! lost-quantity:int=0"),
            ),
            "garment-list": (
                "garment issues by status, worker or site",
                call(ga.list_issues, "status", "worker", "site", "limit"),
                c.spec("status worker site @limit"),
            ),
            "exchange-due": (
                "open exchanges past due (exit 1 when any)",
                call(ga.exchange_due, "as_of", "site", "limit", negative_rows=True),
                c.spec("as-of! site @limit"),
            ),
            "ppe-check": (
                "record a PPE-for-trades compliance check",
                call(
                    pp.record_ppe_check,
                    "code",
                    "worker",
                    "ppe_kind",
                    "checked_on",
                    "expires_on",
                    "result",
                    actor=True,
                ),
                c.spec(
                    "code! worker! ppe-kind! checked-on! expires-on!",
                    "result:default=pass",
                ),
            ),
            "ppe-compliance": (
                "latest-check PPE compliance (exit 1 on non-compliant workers)",
                _compliance,
                c.spec("as-of! site"),
            ),
        },
    )
    register_ops(group)
