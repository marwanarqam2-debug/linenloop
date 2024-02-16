"""Workwear command group: PPE compliance leaves.

Personalisation, locker and economics leaves live in
:mod:`linenloop.cli.workwear_ops` and
:mod:`linenloop.cli.workwear_costs`; all three register into the
single ``workwear`` group. Dates are explicit arguments throughout
-- compliance is judged at the date the operator states, never at
an assumed today. Exit 1 is the negative answer: inspections due,
a non-compliant wearer or site, escalations open after a sweep.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    ppe_assets,
    ppe_categories,
    ppe_inspections,
    ppe_issues,
)
from linenloop.cli import common as c
from linenloop.cli import (
    workwear_compliance,
    workwear_costs,
    workwear_lockers,
    workwear_ops,
)
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg = c.required, c.integer
LIMIT = c.LIMIT_ARG


def _category_add(db: Database, a: Args) -> Result:
    return ppe_categories.add_category(
        db,
        c.actor_from(a),
        a.code,
        a.name,
        a.body_area,
        a.inspection_interval_days,
        standard_ref=a.standard_ref or "",
        max_service_days=a.max_service_days,
        requires_fit_test=a.requires_fit_test,
    ), 0


def _requirement_add(db: Database, a: Args) -> Result:
    return ppe_categories.add_requirement(
        db,
        c.actor_from(a),
        a.code,
        a.customer,
        a.category,
        a.min_quantity,
        a.effective_from,
        site_code=a.site,
        contract_code=a.contract,
        department=a.department or "",
        effective_to=a.effective_to,
    ), 0


def _asset_add(db: Database, a: Args) -> Result:
    return ppe_assets.add_asset(
        db,
        c.actor_from(a),
        a.code,
        a.category,
        a.manufactured_on,
        expires_on=a.expires_on,
        item_code=a.item,
        piece_tag=a.piece,
        serial=a.serial or "",
        size_label=a.size or "",
    ), 0


def _issue(db: Database, a: Args) -> Result:
    return ppe_issues.issue_asset(
        db,
        c.actor_from(a),
        a.code,
        a.asset,
        a.wearer,
        a.issued_on,
        due_back_on=a.due_back_on,
    ), 0


def _return(db: Database, a: Args) -> Result:
    return ppe_issues.return_asset(
        db, c.actor_from(a), a.code, a.returned_on, a.condition, note=a.note or ""
    ), 0


def _inspect(db: Database, a: Args) -> Result:
    return ppe_inspections.record_inspection(
        db,
        c.actor_from(a),
        a.code,
        a.asset,
        a.inspected_on,
        a.result,
        inspector_code=a.inspector,
        defect=a.defect or "",
        notes=a.notes or "",
    ), 0


def _fit_test(db: Database, a: Args) -> Result:
    return ppe_inspections.record_fit_test(
        db,
        c.actor_from(a),
        a.code,
        a.wearer,
        a.category,
        a.tested_on,
        a.expires_on,
        a.result,
        a.method,
        tester_code=a.tester,
        notes=a.notes or "",
    ), 0


def _register_ppe(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "ppe-category-add": (
                "register a PPE category",
                _category_add,
                (
                    req("--code"),
                    req("--name"),
                    req("--body-area"),
                    int_arg("--inspection-interval-days"),
                    "--standard-ref",
                    ("--max-service-days", {"type": int}),
                    c.flag("--requires-fit-test"),
                ),
            ),
            "ppe-category-list": (
                "list PPE categories",
                lambda db, a: (ppe_categories.list_categories(db, a.status, a.limit), 0),
                ("--status", LIMIT),
            ),
            "ppe-category-retire": (
                "retire a PPE category",
                c.status_handler(ppe_categories.set_category_status, "retired"),
                ("code",),
            ),
            "ppe-requirement-add": (
                "state a PPE requirement for in-scope wearers",
                _requirement_add,
                (
                    req("--code"),
                    req("--customer"),
                    req("--category"),
                    int_arg("--min-quantity"),
                    req("--effective-from"),
                    "--site",
                    "--contract",
                    "--department",
                    "--effective-to",
                ),
            ),
            "ppe-requirement-list": (
                "list PPE requirements",
                lambda db, a: (
                    ppe_categories.list_requirements(db, a.customer, a.category, a.status, a.limit),
                    0,
                ),
                ("--customer", "--category", "--status", LIMIT),
            ),
            "ppe-requirement-retire": (
                "retire a PPE requirement",
                c.status_handler(ppe_categories.set_requirement_status, "retired"),
                ("code",),
            ),
            "ppe-asset-add": (
                "register one PPE asset",
                _asset_add,
                (
                    req("--code"),
                    req("--category"),
                    req("--manufactured-on"),
                    "--expires-on",
                    "--item",
                    "--piece",
                    "--serial",
                    "--size",
                ),
            ),
            "ppe-asset-list": (
                "list PPE assets",
                lambda db, a: (ppe_assets.list_assets(db, a.category, a.status, a.limit), 0),
                ("--category", "--status", LIMIT),
            ),
            "ppe-asset-retire": (
                "retire a PPE asset",
                lambda db, a: (
                    ppe_assets.set_asset_status(
                        db, c.actor_from(a), a.code, "retired", note=a.note or ""
                    ),
                    0,
                ),
                ("code", "--note"),
            ),
            "ppe-issue": (
                "issue a PPE asset to a wearer",
                _issue,
                (
                    req("--code"),
                    req("--asset"),
                    req("--wearer"),
                    req("--issued-on"),
                    "--due-back-on",
                ),
            ),
            "ppe-return": (
                "return an issued PPE asset with its condition",
                _return,
                ("code", req("--returned-on"), req("--condition"), "--note"),
            ),
            "ppe-inspect": (
                "record a PPE inspection",
                _inspect,
                (
                    req("--code"),
                    req("--asset"),
                    req("--inspected-on"),
                    req("--result"),
                    "--inspector",
                    "--defect",
                    "--notes",
                ),
            ),
            "ppe-inspection-due": (
                "PPE assets due inspection (exit 1 when any)",
                lambda db, a: c.negative(
                    ppe_inspections.inspections_due(db, a.as_of, a.within_days)
                ),
                (req("--as-of"), int_arg("--within-days")),
            ),
            "ppe-fit-test": (
                "record a wearer fit test",
                _fit_test,
                (
                    req("--code"),
                    req("--wearer"),
                    req("--category"),
                    req("--tested-on"),
                    req("--expires-on"),
                    req("--result"),
                    req("--method"),
                    "--tester",
                    "--notes",
                ),
            ),
        },
    )


def register(groups: SubParsers) -> None:
    group = c.add_group(
        groups, "workwear", "industrial workwear: PPE, personalisation, lockers, cost models"
    )
    _register_ppe(group)
    workwear_compliance.register(group)
    workwear_ops.register(group)
    workwear_lockers.register(group)
    workwear_costs.register(group)
