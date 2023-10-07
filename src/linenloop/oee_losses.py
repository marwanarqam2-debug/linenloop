"""OEE loss tree: categories, timed stop events, rollups and Pareto.

Overall equipment effectiveness decomposes into availability,
performance and quality, and every lost minute belongs somewhere in
that decomposition. ``oee_loss_categories`` is the tree those minutes
hang on -- breakdowns split into mechanical/electrical, quality into
rewash/reject -- and ``oee_events`` records each stop against a leaf.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import ensure_new_code, fetch_by_code

LOSS_KINDS = ("availability", "performance", "quality", "planned")
CATEGORY_STATUSES = ("active", "retired")
MAX_TREE_DEPTH = 6

# (code, name, kind, parent_code, is_planned) -- the six big losses,
# split the way a laundry actually loses time.
DEFAULT_CATEGORIES: tuple[tuple[str, str, str, str | None, bool], ...] = (
    ("planned_stop", "Planned stops", "planned", None, True),
    ("changeover", "Programme changeover", "planned", "planned_stop", True),
    ("planned_maintenance", "Planned maintenance", "planned", "planned_stop", True),
    ("breaks", "Breaks and meetings", "planned", "planned_stop", True),
    ("availability_loss", "Availability losses", "availability", None, False),
    ("breakdown", "Breakdown", "availability", "availability_loss", False),
    (
        "breakdown_mechanical",
        "Mechanical breakdown",
        "availability",
        "breakdown",
        False,
    ),
    (
        "breakdown_electrical",
        "Electrical breakdown",
        "availability",
        "breakdown",
        False,
    ),
    (
        "waiting_linen",
        "Waiting for soiled linen",
        "availability",
        "availability_loss",
        False,
    ),
    (
        "waiting_operator",
        "Waiting for operator",
        "availability",
        "availability_loss",
        False,
    ),
    ("minor_stop", "Minor stops and idling", "performance", None, False),
    ("speed_loss", "Reduced speed", "performance", "minor_stop", False),
    ("quality_loss", "Quality losses", "quality", None, False),
    ("rewash", "Rewash", "quality", "quality_loss", False),
    ("reject", "Reject / condemned", "quality", "quality_loss", False),
    ("startup_reject", "Start-up rejects", "quality", "quality_loss", False),
)


def get_category(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        "SELECT * FROM oee_loss_categories WHERE code = ?",
        code,
        "loss category",
        "category code",
    )


def _ancestors(db: Database, code: str) -> list[str]:
    chain: list[str] = []
    current: str | None = code
    while current is not None:
        if current in chain:
            raise StateError(f"loss category cycle at {current}")
        chain.append(current)
        row = db.query_one("SELECT parent_code FROM oee_loss_categories WHERE code = ?", (current,))
        current = str(row["parent_code"]) if row and row["parent_code"] else None
    return chain


@mutation
def add_loss_category(
    db: Database,
    actor: str,
    code: str,
    name: str,
    kind: str,
    parent_code: str | None = None,
    is_planned: bool = False,
) -> Row:
    code = v.require_code(code, "category code")
    kind = v.require_choice(kind, LOSS_KINDS, "loss kind")
    if kind == "planned":
        is_planned = True
    if parent_code is not None:
        parent = get_category(db, parent_code)
        if parent["status"] != "active":
            raise StateError(f"loss category {parent_code} is retired")
        if len(_ancestors(db, parent_code)) >= MAX_TREE_DEPTH:
            raise ValidationError(f"loss tree is at most {MAX_TREE_DEPTH} levels deep")
        if bool(parent["is_planned"]) != is_planned:
            raise ConflictError(
                f"category {code} planned={is_planned} disagrees with parent"
                f" {parent_code} planned={bool(parent['is_planned'])}"
            )
    ensure_new_code(db, "oee_loss_categories", code, "loss category")
    cursor = db.execute(
        "INSERT INTO oee_loss_categories (code, parent_code, name, kind, is_planned,"
        " created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (
            code,
            parent_code,
            v.require_text(name, "name", 100),
            kind,
            1 if is_planned else 0,
            utc_now(),
        ),
    )
    category_id = int(cursor.lastrowid or 0)
    db.audit(
        actor,
        "oee.category_add",
        "oee_loss_category",
        category_id,
        {"code": code, "kind": kind, "parent": parent_code or ""},
    )
    return get_category(db, code)


@mutation
def seed_loss_categories(db: Database, actor: str) -> Row:
    """Install the default loss tree; existing codes are left alone."""
    created: list[str] = []
    skipped: list[str] = []
    for code, name, kind, parent, planned in DEFAULT_CATEGORIES:
        if db.query_one("SELECT id FROM oee_loss_categories WHERE code = ?", (code,)):
            skipped.append(code)
            continue
        add_loss_category(db, actor, code, name, kind, parent, planned)
        created.append(code)
    return {"created": created, "skipped": skipped, "total": len(DEFAULT_CATEGORIES)}


def list_loss_categories(
    db: Database, kind: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    status = v.check_listing(limit, status, CATEGORY_STATUSES)
    if kind is not None:
        kind = v.require_choice(kind, LOSS_KINDS, "loss kind")
    return db.query(
        "SELECT * FROM oee_loss_categories"
        " WHERE (? IS NULL OR kind = ?) AND (? IS NULL OR status = ?)"
        " ORDER BY code LIMIT ?",
        (kind, kind, status, status, limit),
    )


def category_tree(db: Database) -> list[Row]:
    """Categories flattened depth-first with depth and path."""
    rows = list_loss_categories(db, limit=10000)
    by_parent: dict[str | None, list[Row]] = {}
    for row in rows:
        parent = str(row["parent_code"]) if row["parent_code"] else None
        by_parent.setdefault(parent, []).append(row)
    flattened: list[Row] = []

    def walk(parent: str | None, depth: int, path: str) -> None:
        for row in sorted(by_parent.get(parent, []), key=lambda r: str(r["code"])):
            code = str(row["code"])
            flattened.append({**row, "depth": depth, "path": f"{path}/{code}" if path else code})
            walk(code, depth + 1, f"{path}/{code}" if path else code)

    walk(None, 0, "")
    return flattened
