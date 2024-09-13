"""ESG report definitions: framework, boundary, scope set, methodology.

A definition is the standing answer to "what does this report
cover?" -- the framework it claims, the consolidation boundary
(operational/financial control or equity share), the plant boundary
(one plant, or explicitly ``ALL``), the scopes included and the
methodology note. Generated reports snapshot their figures against
a definition, so changing coverage means a new definition or a
restatement, never a quiet edit to history. Retiring a definition
stops new reports; existing reports stay readable.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError
from linenloop.esg_common import (
    BOUNDARIES,
    create_row,
    get_row,
    list_rows,
    parse_scopes,
    plant_code_of,
    plant_id_for,
    scopes_text,
    stamp,
)
from linenloop.records import check_transition, record_status_change

_SELECT = (
    "SELECT x.*, p.code AS plant_code FROM esg_report_definitions x"
    " LEFT JOIN plants p ON p.id = x.plant_id"
)
STATUSES = ("active", "retired")
_TRANSITIONS = {"active": ("retired",), "retired": ()}


def _shape(db: Database, row: Row) -> Row:
    row["plant_code"] = row["plant_code"] or "ALL"
    row["scopes"] = [int(part) for part in str(row["included_scopes"]).split(",")]
    return row


@mutation
def add_definition(
    db: Database,
    actor: str,
    code: str,
    name: str,
    framework: str,
    boundary_approach: str,
    plant_code: str,
    scopes: str,
    methodology: str,
) -> Row:
    """Create a definition; every coverage choice is explicit."""
    code = v.require_code(code, "definition code")
    parsed = parse_scopes(scopes)
    create_row(
        db,
        actor,
        "esg_report_definitions",
        "esg_definition",
        "report definition",
        {
            "code": code,
            "name": v.require_text(name, "name"),
            "framework": v.require_text(framework, "framework"),
            "boundary_approach": v.require_choice(
                boundary_approach, BOUNDARIES, "boundary approach"
            ),
            "plant_id": plant_id_for(db, plant_code),
            "included_scopes": scopes_text(parsed),
            "methodology": v.require_text(methodology, "methodology", 2000),
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "scopes": scopes_text(parsed), "plant": plant_code.strip()},
    )
    return get_definition(db, code)


def get_definition(db: Database, code: str) -> Row:
    return _shape(db, get_row(db, _SELECT, code, "report definition"))


def list_definitions(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, STATUSES)
    rows = list_rows(db, _SELECT, "x.code", limit, ("x.status", cleaned))
    return [_shape(db, row) for row in rows]


@mutation
def retire_definition(db: Database, actor: str, code: str) -> Row:
    row = get_definition(db, code)
    check_transition(str(row["status"]), "retired", _TRANSITIONS, "report definition", code)
    record_status_change(
        db, actor, "esg_report_definitions", "esg_definition", code, row, "retired"
    )
    return get_definition(db, code)


def require_active_definition(db: Database, code: str) -> Row:
    row = get_definition(db, code)
    if row["status"] != "active":
        raise StateError(f"report definition {code} is retired; new reports need an active one")
    return row


def definition_plant_code(db: Database, definition: Row) -> str:
    return plant_code_of(db, definition["plant_id"])


def definition_scopes(definition: Row) -> tuple[int, ...]:
    return parse_scopes(str(definition["included_scopes"]))


__all__ = [
    "add_definition",
    "definition_plant_code",
    "definition_scopes",
    "get_definition",
    "list_definitions",
    "require_active_definition",
    "retire_definition",
]


def definition_summary(db: Database, code: str) -> dict[str, object]:
    """A definition with its report chain and checklist state."""
    definition = get_definition(db, code)
    reports = db.query(
        "SELECT status, COUNT(*) AS n, MAX(version) AS latest_version"
        " FROM esg_reports WHERE definition_id = ? GROUP BY status",
        (definition["id"],),
    )
    items = db.query_one(
        "SELECT COUNT(*) AS n FROM esg_disclosure_items"
        " WHERE definition_id = ? AND status = 'active'",
        (definition["id"],),
    )
    findings = db.query_one(
        "SELECT COUNT(*) AS n FROM esg_assurance_findings f"
        " JOIN esg_reports r ON r.id = f.report_id"
        " WHERE r.definition_id = ? AND f.status IN ('open', 'responded')",
        (definition["id"],),
    )
    return {
        "code": code,
        "framework": definition["framework"],
        "boundary_approach": definition["boundary_approach"],
        "plant_code": definition["plant_code"],
        "included_scopes": definition["included_scopes"],
        "status": definition["status"],
        "reports_by_status": {str(r["status"]): int(r["n"]) for r in reports},
        "active_disclosure_items": int(items["n"]) if items else 0,
        "open_findings": int(findings["n"]) if findings else 0,
    }
