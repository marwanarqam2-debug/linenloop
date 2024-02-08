"""PPE inspections and fit tests.

An inspection moves the asset's next-due date by the category
interval from the inspection date -- not from the old due date, so
a late inspection does not quietly shorten the next interval. A
failed inspection quarantines the asset even while issued (the
issue stays open so the holding is visible, but compliance stops
counting it); a repair result sends it to repair. A fit test is
per wearer and category: passing one for a respirator says nothing
about a harness.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop import workwear_common as w
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError
from linenloop.ppe_assets import get_asset
from linenloop.ppe_categories import active_category, get_category
from linenloop.records import ensure_new_code, fetch_by_code, list_select
from linenloop.uniforms import get_wearer

INSPECTION_RESULTS = ("pass", "fail", "repair")
FIT_RESULTS = ("pass", "fail")
FIT_METHODS = ("qualitative", "quantitative", "user_seal_check", "sizing")

_INSPECTION_SELECT = (
    "SELECT n.*, a.code AS asset_code, cat.code AS category_code,"
    " st.code AS inspector_code FROM ppe_inspections n"
    " JOIN ppe_assets a ON a.id = n.asset_id"
    " JOIN ppe_categories cat ON cat.id = a.category_id"
    " LEFT JOIN staff st ON st.id = n.inspector_staff_id"
)
_FIT_SELECT = (
    "SELECT f.*, wr.code AS wearer_code, cat.code AS category_code,"
    " st.code AS tester_code FROM ppe_fit_tests f"
    " JOIN wearers wr ON wr.id = f.wearer_id"
    " JOIN ppe_categories cat ON cat.id = f.category_id"
    " LEFT JOIN staff st ON st.id = f.tester_staff_id"
)


@mutation
def record_inspection(
    db: Database,
    actor: str,
    code: str,
    asset_code: str,
    inspected_on: str,
    result: str,
    inspector_code: str | None = None,
    defect: str = "",
    notes: str = "",
) -> Row:
    """Record one inspection and move the asset accordingly.

    A fail or repair result must name the defect: "failed, reason
    unstated" cannot be acted on or audited. Inspecting a retired
    or lost asset is refused -- there is nothing to inspect.
    """
    code = v.require_code(code)
    ensure_new_code(db, "ppe_inspections", code, "PPE inspection")
    asset = get_asset(db, asset_code)
    if asset["status"] in ("retired", "lost"):
        raise StateError(f"asset {asset_code} is {asset['status']}; nothing to inspect")
    inspected = w.parse_day(inspected_on, "inspected date")
    if inspected.isoformat() < str(asset["manufactured_on"]):
        raise StateError("inspection date is before the asset was manufactured")
    result = v.require_choice(result, INSPECTION_RESULTS, "inspection result")
    defect = v.optional_text(defect, "defect")
    if result != "pass" and not defect:
        raise StateError(f"a {result} inspection must name the defect")
    inspector = w.optional_staff(db, inspector_code, "inspector")
    category = get_category(db, str(asset["category_code"]))
    next_due: str | None = None
    if result == "pass":
        next_due = w.day_plus(inspected, int(category["inspection_interval_days"]))
        if next_due > str(asset["expires_on"]):
            # Inspection cannot extend life past expiry; the due date
            # is capped at expiry so the asset surfaces for renewal.
            next_due = str(asset["expires_on"])
    cursor = db.execute(
        "INSERT INTO ppe_inspections (code, asset_id, inspector_staff_id,"
        " inspected_on, result, next_due_on, defect, notes, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            asset["id"],
            inspector["id"] if inspector else None,
            inspected.isoformat(),
            result,
            next_due,
            defect,
            v.optional_text(notes, "notes"),
            actor,
            utc_now(),
        ),
    )
    if result == "pass":
        new_status = "issued" if asset["status"] == "issued" else "in_stock"
        db.execute(
            "UPDATE ppe_assets SET status = ?, next_inspection_on = ?,"
            " condition_note = '' WHERE id = ?",
            (new_status, next_due, asset["id"]),
        )
    elif result == "fail":
        db.execute(
            "UPDATE ppe_assets SET status = 'quarantined', condition_note = ? WHERE id = ?",
            (defect, asset["id"]),
        )
    else:
        db.execute(
            "UPDATE ppe_assets SET status = 'repair', condition_note = ? WHERE id = ?",
            (defect, asset["id"]),
        )
    db.audit(
        actor,
        "ppe_inspection.record",
        "ppe_inspection",
        int(cursor.lastrowid or 0),
        {"code": code, "asset": asset_code, "result": result},
    )
    return get_inspection(db, code)


def get_inspection(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        _INSPECTION_SELECT + " WHERE n.code = ?",
        code,
        "PPE inspection",
        "inspection code",
    )


def list_inspections(db: Database, asset_code: str | None = None, limit: int = 500) -> list[Row]:
    v.check_listing(limit)
    if asset_code is not None:
        get_asset(db, asset_code)
    return list_select(db, _INSPECTION_SELECT, "n.code", limit, ("a.code", asset_code))


def inspections_due(db: Database, as_of: str, within_days: int) -> list[Row]:
    """Assets due inspection by the horizon, overdue included, worst first."""
    day = w.parse_day(as_of, "as of")
    horizon = w.day_plus(day, w.require_count(within_days, "within days", 0, 3650))
    rows = db.query(
        "SELECT a.code AS asset_code, cat.code AS category_code, a.status,"
        " a.next_inspection_on, a.expires_on FROM ppe_assets a"
        " JOIN ppe_categories cat ON cat.id = a.category_id"
        " WHERE a.status NOT IN ('retired', 'lost')"
        " AND a.next_inspection_on <= ?"
        " ORDER BY a.next_inspection_on, a.code",
        (horizon,),
    )
    for row in rows:
        row["days_left"] = (
            w.parse_day(str(row["next_inspection_on"]), "next inspection") - day
        ).days
    return rows


@mutation
def record_fit_test(
    db: Database,
    actor: str,
    code: str,
    wearer_code: str,
    category_code: str,
    tested_on: str,
    expires_on: str,
    result: str,
    method: str,
    tester_code: str | None = None,
    notes: str = "",
) -> Row:
    """Record a fit test with an explicit expiry.

    The validity period is the operator's stated policy, never a
    default invented here: a test with no expiry would pass a
    wearer forever.
    """
    code = v.require_code(code)
    ensure_new_code(db, "ppe_fit_tests", code, "fit test")
    wearer = w.active_wearer(db, wearer_code)
    category = active_category(db, category_code)
    tested = w.parse_day(tested_on, "tested date")
    expires = w.parse_day(expires_on, "fit test expiry")
    w.check_date_order(tested, expires, "tested date", "fit test expiry")
    if expires == tested:
        raise StateError("fit test expiry must be after the test date")
    tester = w.optional_staff(db, tester_code, "tester")
    cursor = db.execute(
        "INSERT INTO ppe_fit_tests (code, wearer_id, category_id,"
        " tester_staff_id, tested_on, expires_on, result, method, notes,"
        " actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            wearer["id"],
            category["id"],
            tester["id"] if tester else None,
            tested.isoformat(),
            expires.isoformat(),
            v.require_choice(result, FIT_RESULTS, "fit test result"),
            v.require_choice(method, FIT_METHODS, "fit test method"),
            v.optional_text(notes, "notes"),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "ppe_fit_test.record",
        "ppe_fit_test",
        int(cursor.lastrowid or 0),
        {"code": code, "wearer": wearer_code, "category": category_code},
    )
    return fetch_by_code(db, _FIT_SELECT + " WHERE f.code = ?", code, "fit test")


def list_fit_tests(db: Database, wearer_code: str | None = None, limit: int = 500) -> list[Row]:
    v.check_listing(limit)
    if wearer_code is not None:
        get_wearer(db, wearer_code)
    return list_select(db, _FIT_SELECT, "f.code", limit, ("wr.code", wearer_code))


def valid_fit_test(db: Database, wearer_id: int, category_id: int, as_of: str) -> Row | None:
    """The wearer's current passing fit test for a category, if any.

    The latest test on or before ``as_of`` decides: a later failure
    overrides an earlier pass even if the pass has not expired.
    """
    latest = db.query_one(
        "SELECT * FROM ppe_fit_tests WHERE wearer_id = ? AND category_id = ?"
        " AND tested_on <= ? ORDER BY tested_on DESC, id DESC LIMIT 1",
        (wearer_id, category_id, as_of),
    )
    if latest is None or latest["result"] != "pass":
        return None
    if str(latest["expires_on"]) < as_of:
        return None
    return latest
