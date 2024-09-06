"""Opening pipeline: site approval to launch checklist.

A project moves prospect -> site_review -> site_approved -> buildout
-> training -> ready -> launched (or abandoned, with a reason). The
checklist template is fixed and stated here -- ten required items
with due offsets from the target opening date -- and stage gates
read it: site approval needs the site items, training needs the
buildout items, ready needs training, and launch needs every
required item done or waived, an active agreement belonging to the
franchisee, and a plant assignment covering the launch date.
Permits, insurance and brand inspection cannot be waived.
"""

from __future__ import annotations

from datetime import date, timedelta

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.franchise_agreements import get_agreement
from linenloop.franchise_common import parse_on
from linenloop.franchisees import require_franchisee
from linenloop.plants import get_plant
from linenloop.records import ensure_new_code, fetch_by_code, list_select
from linenloop.territories import get_territory

OPENING_STAGES = (
    "prospect",
    "site_review",
    "site_approved",
    "buildout",
    "training",
    "ready",
    "launched",
    "abandoned",
)
# (item_key, label, gate stage it must clear, due days before target, waivable)
CHECKLIST: tuple[tuple[str, str, str, int, bool], ...] = (
    ("site_lease", "Signed site lease", "site_approved", 90, True),
    ("permits", "Operating permits granted", "site_approved", 60, False),
    ("buildout_complete", "Buildout complete", "training", 30, True),
    ("equipment_installed", "Laundry equipment installed", "training", 21, True),
    ("staff_hired", "Opening staff hired", "ready", 14, True),
    ("training_complete", "Franchise training complete", "ready", 7, True),
    ("insurance_bound", "Insurance bound", "launched", 7, False),
    ("it_systems", "IT and POS systems live", "launched", 3, True),
    ("opening_stock", "Opening linen stock received", "launched", 2, True),
    ("brand_inspection", "Brand inspection passed", "launched", 1, False),
)
_SELECT = (
    "SELECT p.*, f.code AS franchisee_code, a.code AS agreement_code, "
    "t.code AS territory_code, pl.code AS plant_code "
    "FROM franchise_opening_projects p JOIN franchisees f ON f.id = p.franchisee_id "
    "LEFT JOIN franchise_agreements a ON a.id = p.agreement_id "
    "LEFT JOIN territories t ON t.id = p.territory_id "
    "LEFT JOIN plants pl ON pl.id = p.plant_id"
)


@mutation
def add_opening(
    db: Database,
    actor: str,
    code: str,
    franchisee_code: str,
    site_name: str,
    target_open_on: str,
    agreement_code: str | None = None,
    territory_code: str | None = None,
    plant_code: str | None = None,
) -> Row:
    code = v.require_code(code, "opening code")
    target = parse_on(target_open_on, "target opening date")
    franchisee = require_franchisee(db, franchisee_code, "prospect", "active")
    agreement_id = territory_id = plant_id = None
    if agreement_code:
        agreement = get_agreement(db, agreement_code)
        if int(agreement["franchisee_id"]) != int(franchisee["id"]):
            raise ValidationError(
                f"agreement {agreement_code} belongs to "
                f"{agreement['franchisee_code']}, not {franchisee_code}"
            )
        agreement_id = int(agreement["id"])
    if territory_code:
        territory_id = int(get_territory(db, territory_code)["id"])
    if plant_code:
        plant_id = int(get_plant(db, plant_code)["id"])
    ensure_new_code(db, "franchise_opening_projects", code, "opening project")
    cursor = db.execute(
        "INSERT INTO franchise_opening_projects (code, franchisee_id, agreement_id,"
        " territory_id, plant_id, site_name, target_open_on, created_by, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            franchisee["id"],
            agreement_id,
            territory_id,
            plant_id,
            v.require_text(site_name, "site name"),
            target.isoformat(),
            actor,
            utc_now(),
        ),
    )
    project_id = int(cursor.lastrowid or 0)
    for item_key, label, _gate, offset, _waivable in CHECKLIST:
        db.execute(
            "INSERT INTO franchise_opening_items (project_id, item_key, label, due_on)"
            " VALUES (?, ?, ?, ?)",
            (project_id, item_key, label, (target - timedelta(days=offset)).isoformat()),
        )
    db.audit(
        actor,
        "franchise_opening.add",
        "franchise_opening_project",
        project_id,
        {"code": code, "franchisee": franchisee_code, "target_open_on": target.isoformat()},
    )
    return get_opening(db, code)


def get_opening(db: Database, code: str, as_of: str | None = None) -> Row:
    row = fetch_by_code(db, _SELECT + " WHERE p.code = ?", code, "opening project", "opening code")
    items = db.query(
        "SELECT * FROM franchise_opening_items WHERE project_id = ? ORDER BY due_on, item_key",
        (row["id"],),
    )
    if as_of:
        day = parse_on(as_of, "as-of date")
        for item in items:
            item["overdue"] = (
                item["status"] == "pending" and date.fromisoformat(str(item["due_on"])) < day
            )
    row["items"] = items
    row["items_done"] = sum(1 for i in items if i["status"] in ("done", "waived"))
    row["items_total"] = len(items)
    return row


def list_openings(
    db: Database, status: str | None = None, franchisee_code: str | None = None, limit: int = 500
) -> list[Row]:
    checked = v.check_listing(limit, status, OPENING_STAGES)
    return list_select(
        db,
        _SELECT,
        "p.target_open_on, p.code",
        limit,
        ("p.status", checked),
        ("f.code", franchisee_code),
    )


def _gate_blockers(db: Database, project_id: int, stage: str) -> list[str]:
    gates = [
        key
        for key, _label, gate, _off, _w in CHECKLIST
        if OPENING_STAGES.index(gate) <= OPENING_STAGES.index(stage)
    ]
    if not gates:
        return []
    marks = ", ".join("?" for _ in gates)
    rows = db.query(
        f"SELECT item_key FROM franchise_opening_items WHERE project_id = ? "  # noqa: S608
        f"AND required = 1 AND status = 'pending' AND item_key IN ({marks}) "
        "ORDER BY item_key",
        (project_id, *gates),
    )
    return [str(r["item_key"]) for r in rows]


@mutation
def advance_opening(
    db: Database, actor: str, code: str, stage: str, on: str, reason: str = ""
) -> Row:
    """Move one stage forward (or abandon, with a reason); gates enforced."""
    stage = v.require_choice(stage, OPENING_STAGES[1:], "stage")
    day = parse_on(on, "stage date")
    row = get_opening(db, code)
    current = str(row["status"])
    if current in ("launched", "abandoned"):
        raise StateError(f"opening {code} is {current}; it cannot move")
    if stage == "abandoned":
        reason = v.require_text(reason, "abandon reason")
        db.execute(
            "UPDATE franchise_opening_projects SET status = 'abandoned', "
            "abandon_reason = ? WHERE id = ?",
            (reason, row["id"]),
        )
    else:
        expected = OPENING_STAGES[OPENING_STAGES.index(current) + 1]
        if stage != expected:
            raise StateError(
                f"opening {code} is {current}; the next stage is {expected}, not {stage}"
            )
        blockers = _gate_blockers(db, int(row["id"]), stage)
        if blockers:
            raise ConflictError(
                f"opening {code} cannot reach {stage}; checklist "
                f"items pending: {', '.join(blockers)}"
            )
        if stage == "launched":
            if not row["agreement_code"]:
                raise ConflictError(f"opening {code} has no agreement; launch needs one")
            agreement = get_agreement(db, str(row["agreement_code"]))
            if agreement["status"] != "active":
                raise StateError(
                    f"agreement {row['agreement_code']} is "
                    f"{agreement['status']}; launch needs it active"
                )
            assignment = db.query_one(
                "SELECT code FROM franchise_plant_assignments WHERE agreement_id = ? "
                "AND starts_on <= ? AND COALESCE(ended_on, ends_on) >= ?",
                (agreement["id"], day.isoformat(), day.isoformat()),
            )
            if not assignment:
                raise ConflictError(
                    f"agreement {row['agreement_code']} operates no "
                    f"plant on {on}; launch needs an assignment"
                )
            db.execute(
                "UPDATE franchise_opening_projects SET status = 'launched', "
                "launched_on = ? WHERE id = ?",
                (day.isoformat(), row["id"]),
            )
        else:
            db.execute(
                "UPDATE franchise_opening_projects SET status = ? WHERE id = ?", (stage, row["id"])
            )
    db.audit(
        actor,
        "franchise_opening.advance",
        "franchise_opening_project",
        int(row["id"]),
        {"code": code, "from": current, "to": stage, "on": day.isoformat()},
    )
    return get_opening(db, code)


@mutation
def set_opening_item(
    db: Database,
    actor: str,
    code: str,
    item_key: str,
    status: str,
    on: str,
    evidence_ref: str = "",
    reason: str = "",
) -> Row:
    """Complete an item with evidence, or waive a waivable one with a reason."""
    status = v.require_choice(status, ("done", "waived"), "item status")
    day = parse_on(on, "item date")
    template = {
        key: (label, gate, offset, waivable) for key, label, gate, offset, waivable in CHECKLIST
    }
    if item_key not in template:
        raise ValidationError(f"unknown checklist item: {item_key!r}")
    project = get_opening(db, code)
    if project["status"] in ("launched", "abandoned"):
        raise StateError(f"opening {code} is {project['status']}; its checklist is closed")
    item = db.query_one(
        "SELECT * FROM franchise_opening_items WHERE project_id = ? AND item_key = ?",
        (project["id"], item_key),
    )
    if item is None:  # template changed after creation; say so, do not invent
        raise StateError(f"opening {code} has no checklist item {item_key}")
    if item["status"] != "pending":
        raise StateError(f"item {item_key} is already {item['status']}")
    if status == "done":
        evidence = v.require_text(evidence_ref, "evidence reference", 200)
        db.execute(
            "UPDATE franchise_opening_items SET status = 'done', completed_on = ?, "
            "evidence_ref = ? WHERE id = ?",
            (day.isoformat(), evidence, item["id"]),
        )
    else:
        if not template[item_key][3]:
            raise StateError(f"item {item_key} cannot be waived")
        reason = v.require_text(reason, "waive reason")
        db.execute(
            "UPDATE franchise_opening_items SET status = 'waived', completed_on = ?, "
            "waive_reason = ? WHERE id = ?",
            (day.isoformat(), reason, item["id"]),
        )
    db.audit(
        actor,
        "franchise_opening.item",
        "franchise_opening_project",
        int(project["id"]),
        {"code": code, "item": item_key, "status": status},
    )
    return get_opening(db, code)
