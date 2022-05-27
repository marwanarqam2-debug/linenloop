"""Quality inspections: sample a lot, record defects, decide, dispose.

The plan is fixed when the inspection opens, so the accept number cannot
drift after the defects are seen. Closing applies the plan -- with one
override: any critical defect rejects the lot however clean the rest of
the sample is. A rejected lot gets a disposition, and when the lot is
identified stock at a plant the disposition moves the pieces (rewash to
the wash pool, repair to the repair pool, scrap to retired) in the same
transaction as the decision, so stock and paperwork cannot disagree.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.defects import require_active_defect
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.inventory import move_stock
from linenloop.items import get_item
from linenloop.laundry import get_batch
from linenloop.plants import get_plant
from linenloop.records import ensure_new_code, fetch_by_code
from linenloop.sampling import SamplingPlan, plan_for_lot

INSPECTION_STATUSES = ("open", "closed", "cancelled")
DISPOSITIONS = ("release", "rewash", "repair", "quarantine", "scrap")
_DISPOSITION_POOL = {"rewash": "wash", "repair": "repair", "scrap": "retired"}
_SELECT = (
    "SELECT i.*, p.code AS plant_code, it.code AS item_code, b.code AS batch_code,"
    " COALESCE(SUM(x.quantity), 0) AS defects_found,"
    " COALESCE(SUM(CASE WHEN d.severity = 'critical' THEN x.quantity END), 0)"
    "   AS critical_defects"
    " FROM inspections i LEFT JOIN plants p ON p.id = i.plant_id"
    " LEFT JOIN items it ON it.id = i.item_id"
    " LEFT JOIN wash_batches b ON b.id = i.batch_id"
    " LEFT JOIN inspection_defects x ON x.inspection_id = i.id"
    " LEFT JOIN defect_codes d ON d.id = x.defect_code_id"
)


@mutation
def open_inspection(
    db: Database,
    actor: str,
    code: str,
    lot_size: int,
    aql_basis_points: int = 250,
    plant_code: str | None = None,
    item_code: str | None = None,
    batch_code: str | None = None,
    inspector: str = "",
    inspected_on: str | None = None,
) -> Row:
    code = v.require_code(code, "inspection code")
    plan = plan_for_lot(v.require_int(lot_size, "lot size", 1, 10000000), aql_basis_points)
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else None
    item_id = int(get_item(db, item_code)["id"]) if item_code else None
    batch_id = None
    if batch_code:
        batch = get_batch(db, batch_code)
        batch_id = int(batch["id"])
        if plant_id is None:
            plant_id = batch["plant_id"]
    ensure_new_code(db, "inspections", code, "inspection")
    cursor = db.execute(
        "INSERT INTO inspections (code, plant_id, item_id, batch_id, lot_size, sample_size,"
        " accept_number, reject_number, aql_basis_points, inspector, inspected_on, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            plant_id,
            item_id,
            batch_id,
            plan.lot_size,
            plan.sample_size,
            plan.accept_number,
            plan.reject_number,
            plan.aql_basis_points,
            v.optional_text(inspector, "inspector", 100),
            v.parse_date(inspected_on, "inspection date").isoformat() if inspected_on else None,
            utc_now(),
        ),
    )
    inspection_id = int(cursor.lastrowid or 0)
    db.audit(actor, "inspection.open", "inspection", inspection_id, {"code": code})
    return get_inspection(db, code)


def get_inspection(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        f"{_SELECT} WHERE i.code = ? GROUP BY i.id",
        code,
        "inspection",
        "inspection code",
    )


def list_inspections(
    db: Database, status: str | None = None, plant_code: str | None = None, limit: int = 500
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    if status is not None:
        status = v.require_choice(status, INSPECTION_STATUSES, "status")
    return db.query(
        f"{_SELECT} WHERE (? IS NULL OR i.status = ?) AND (? IS NULL OR p.code = ?)"
        " GROUP BY i.id ORDER BY i.id DESC LIMIT ?",
        (status, status, plant_code, plant_code, limit),
    )


def list_inspection_defects(db: Database, code: str) -> list[Row]:
    inspection = get_inspection(db, code)
    return db.query(
        "SELECT d.code AS defect_code, d.name, d.category, d.severity, x.quantity"
        " FROM inspection_defects x JOIN defect_codes d ON d.id = x.defect_code_id"
        " WHERE x.inspection_id = ? ORDER BY d.severity, d.code",
        (inspection["id"],),
    )


@mutation
def record_defects(db: Database, actor: str, code: str, defects: dict[str, int]) -> Row:
    inspection = get_inspection(db, code)
    if inspection["status"] != "open":
        raise StateError(f"inspection {code} is {inspection['status']}; defects are closed")
    if not defects:
        raise ValidationError("name at least one defect code and quantity")
    added = 0
    for defect_code, quantity in sorted(defects.items()):
        v.require_int(quantity, f"quantity for {defect_code}", 1, 1000000)
        defect = require_active_defect(db, defect_code)
        db.execute(
            "INSERT INTO inspection_defects (inspection_id, defect_code_id, quantity)"
            " VALUES (?, ?, ?)"
            " ON CONFLICT (inspection_id, defect_code_id)"
            " DO UPDATE SET quantity = quantity + excluded.quantity",
            (inspection["id"], defect["id"], quantity),
        )
        added += quantity
    total = int(inspection["defects_found"]) + added
    if total > int(inspection["sample_size"]):
        raise ConflictError(
            f"defects would total {total}, more than the sample of"
            f" {inspection['sample_size']} pieces inspected"
        )
    db.audit(actor, "inspection.defects", "inspection", int(inspection["id"]), {"added": added})
    return get_inspection(db, code)


def _plan_of(inspection: Row) -> SamplingPlan:
    return SamplingPlan(
        lot_size=int(inspection["lot_size"]),
        sample_size=int(inspection["sample_size"]),
        accept_number=int(inspection["accept_number"]),
        reject_number=int(inspection["reject_number"]),
        aql_basis_points=int(inspection["aql_basis_points"]),
    )


@mutation
def close_inspection(db: Database, actor: str, code: str, disposition: str | None = None) -> Row:
    inspection = get_inspection(db, code)
    if inspection["status"] != "open":
        raise StateError(f"inspection {code} is already {inspection['status']}")
    defects_found = int(inspection["defects_found"])
    critical = int(inspection["critical_defects"])
    decision = "reject" if critical > 0 else _plan_of(inspection).decide(defects_found)
    if disposition is None:
        disposition = "release" if decision == "accept" else "quarantine"
    disposition = v.require_choice(disposition, DISPOSITIONS, "disposition")
    if decision == "accept" and disposition != "release":
        raise ConflictError("an accepted lot is released; other dispositions need a rejection")
    if decision == "reject" and disposition == "release":
        raise ConflictError("a rejected lot cannot be released")
    pool = _DISPOSITION_POOL.get(disposition)
    if pool is not None:
        if not inspection["item_code"]:
            raise ConflictError(
                f"disposition {disposition} moves stock, so the inspection"
                " must name the item inspected"
            )
        move_stock(
            db,
            actor,
            str(inspection["item_code"]),
            "plant",
            pool,
            int(inspection["lot_size"]),
            reason=f"inspection {code} {decision}",
            plant_code=inspection["plant_code"],
        )
    db.execute(
        "UPDATE inspections SET status = 'closed', decision = ?, disposition = ? WHERE id = ?",
        (decision, disposition, inspection["id"]),
    )
    db.audit(
        actor,
        "inspection.close",
        "inspection",
        int(inspection["id"]),
        {"decision": decision, "disposition": disposition, "critical": critical},
    )
    return get_inspection(db, code)


@mutation
def cancel_inspection(db: Database, actor: str, code: str) -> Row:
    inspection = get_inspection(db, code)
    if inspection["status"] != "open":
        raise StateError(f"inspection {code} is already {inspection['status']}")
    db.execute("UPDATE inspections SET status = 'cancelled' WHERE id = ?", (inspection["id"],))
    db.audit(actor, "inspection.cancel", "inspection", int(inspection["id"]), {"code": code})
    return get_inspection(db, code)
