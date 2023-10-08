"""Fabric specifications: what each item is made of and tolerates.

A spec is a versioned engineering record for one item: fibre blend
(summing to the whole cloth), weave, weight and finishes, plus the
wash limits compatibility checks and lab gates measure against.
Versions are drafted, then approved; approving a version supersedes
the item's previously approved spec from the new effective date, so
``current_spec`` on any date answers with the cloth that was actually
in service then. Drafts never gate anything.
"""

from __future__ import annotations

from datetime import date, timedelta

from linenloop import textile_common as tc
from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.items import get_item
from linenloop.records import check_transition, ensure_new_code, list_coded

_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "withdrawn"),
    "approved": ("withdrawn",),
    "superseded": (),
    "withdrawn": (),
}


@mutation
def add_spec(
    db: Database,
    actor: str,
    code: str,
    item_code: str,
    blend: str,
    weave: str,
    gsm: int,
    effective_from: str,
    thread_count: int = 0,
    finishes: str = "",
    max_temp_c: int = 60,
    ph_min_tenths: int = 60,
    ph_max_tenths: int = 110,
    chlorine_allowed: bool = False,
    peroxide_allowed: bool = True,
    max_alkali_ml_per_kg: int = 20,
    max_duration_minutes: int = 60,
    mechanical_limit: str = "normal",
    max_shrinkage_bps: int = 300,
    min_colourfastness_tenths: int = 40,
    min_tensile_newtons: int = 200,
    expected_life_washes: int = 100,
    notes: str = "",
) -> Row:
    """Draft the next spec version for an item; approval is separate."""
    code = v.require_code(code, "spec code")
    ensure_new_code(db, "textile_specs", code, "textile spec")
    item = get_item(db, item_code)
    if item["status"] != "active":
        raise StateError(f"item {item_code} is retired; new specs need an active item")
    fibres = tc.parse_blend(blend)
    finish_list = tc.parse_finishes(finishes)
    ph_min = tc.require_ph_tenths(ph_min_tenths, "minimum pH tenths")
    ph_max = tc.require_ph_tenths(ph_max_tenths, "maximum pH tenths")
    if ph_min >= ph_max:
        raise ValidationError("minimum pH must be below maximum pH")
    effective = v.parse_date(effective_from, "effective from")
    row = db.query_one(
        "SELECT COALESCE(MAX(version), 0) AS top FROM textile_specs WHERE item_id = ?",
        (item["id"],),
    )
    version = int(row["top"]) + 1 if row else 1
    cursor = db.execute(
        "INSERT INTO textile_specs (code, item_id, version, weave, gsm, thread_count,"
        " max_temp_c, ph_min_tenths, ph_max_tenths, chlorine_allowed, peroxide_allowed,"
        " max_alkali_ml_per_kg, max_duration_minutes, mechanical_limit,"
        " max_shrinkage_bps, min_colourfastness_tenths, min_tensile_newtons,"
        " expected_life_washes, effective_from, notes, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            item["id"],
            version,
            v.require_choice(weave, tc.WEAVES, "weave"),
            v.require_int(gsm, "gsm", 50, 1200),
            v.require_int(thread_count, "thread count", 0, 1000),
            tc.require_temp_c(max_temp_c, "maximum temperature C"),
            ph_min,
            ph_max,
            int(chlorine_allowed),
            int(peroxide_allowed),
            v.require_int(max_alkali_ml_per_kg, "max alkali ml per kg", 0, 500),
            v.require_int(max_duration_minutes, "max duration minutes", 1, 240),
            v.require_choice(mechanical_limit, tc.MECHANICAL_LEVELS, "mechanical limit"),
            v.require_int(max_shrinkage_bps, "max shrinkage bps", 0, 2000),
            v.require_int(min_colourfastness_tenths, "min colourfastness tenths", 10, 50),
            v.require_int(min_tensile_newtons, "min tensile newtons", 1, 2000),
            v.require_int(expected_life_washes, "expected life washes", 1, 1000),
            effective.isoformat(),
            v.optional_text(notes, "notes"),
            actor,
            utc_now(),
        ),
    )
    spec_id = int(cursor.lastrowid or 0)
    for fibre, bps in fibres.items():
        db.execute(
            "INSERT INTO textile_spec_fibres (spec_id, fibre, percent_bps) VALUES (?, ?, ?)",
            (spec_id, fibre, bps),
        )
    for finish in finish_list:
        db.execute(
            "INSERT INTO textile_spec_finishes (spec_id, finish) VALUES (?, ?)",
            (spec_id, finish),
        )
    db.audit(
        actor,
        "textile.spec_add",
        "textile_spec",
        spec_id,
        {"code": code, "item": item_code, "version": version},
    )
    return get_spec(db, code)


def get_spec(db: Database, code: str) -> Row:
    return tc.decorate_spec(db, tc.spec_row(db, code))


def list_specs(
    db: Database,
    item_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, tc.SPEC_STATUSES)
    item_id = int(get_item(db, item_code)["id"]) if item_code else None
    rows = list_coded(db, "textile_specs", limit, ("item_id", item_id), ("status", status))
    codes = {int(r["id"]): str(r["code"]) for r in db.query("SELECT id, code FROM items")}
    for row in rows:
        row["item_code"] = codes.get(int(row["item_id"]), "")
        tc.decorate_spec(db, row)
    return rows


@mutation
def approve_spec(db: Database, actor: str, code: str, on: str | None = None) -> Row:
    """Approve a draft, superseding the item's current approved spec.

    The superseded spec's window closes the day before the new one
    takes effect; a new version effective on or before its
    predecessor would rewrite history, so it is refused.
    """
    spec = tc.spec_row(db, code)
    check_transition(str(spec["status"]), "approved", _TRANSITIONS, "textile spec", code)
    approved_on = v.parse_date(on, "approved on") if on else date.today()
    previous = db.query_one(
        "SELECT * FROM textile_specs WHERE item_id = ? AND status = 'approved'",
        (spec["item_id"],),
    )
    if previous is not None:
        if str(spec["effective_from"]) <= str(previous["effective_from"]):
            raise ConflictError(
                f"spec {code} is effective {spec['effective_from']}, not after"
                f" approved {previous['code']} ({previous['effective_from']})"
            )
        closes = date.fromisoformat(str(spec["effective_from"])) - timedelta(days=1)
        db.execute(
            "UPDATE textile_specs SET status = 'superseded', effective_to = ? WHERE id = ?",
            (closes.isoformat(), previous["id"]),
        )
    db.execute(
        "UPDATE textile_specs SET status = 'approved', approved_by = ?, approved_on = ?"
        " WHERE id = ?",
        (actor, approved_on.isoformat(), spec["id"]),
    )
    db.audit(
        actor,
        "textile.spec_approve",
        "textile_spec",
        int(spec["id"]),
        {"code": code, "supersedes": previous["code"] if previous else ""},
    )
    return get_spec(db, code)


@mutation
def withdraw_spec(db: Database, actor: str, code: str) -> Row:
    spec = tc.spec_row(db, code)
    check_transition(str(spec["status"]), "withdrawn", _TRANSITIONS, "textile spec", code)
    db.execute("UPDATE textile_specs SET status = 'withdrawn' WHERE id = ?", (spec["id"],))
    db.audit(actor, "textile.spec_withdraw", "textile_spec", int(spec["id"]), {"code": code})
    return get_spec(db, code)


def current_spec(db: Database, item_code: str, as_of: str | None = None) -> Row:
    """The approved spec in force for an item on a date (default today)."""
    item = get_item(db, item_code)
    day = v.parse_date(as_of, "as of") if as_of else date.today()
    row = db.query_one(
        "SELECT s.*, i.code AS item_code FROM textile_specs s"
        " JOIN items i ON i.id = s.item_id WHERE s.item_id = ?"
        " AND s.status IN ('approved', 'superseded') AND s.effective_from <= ?"
        " AND (s.effective_to IS NULL OR s.effective_to >= ?)"
        " ORDER BY s.effective_from DESC LIMIT 1",
        (item["id"], day.isoformat(), day.isoformat()),
    )
    if row is None:
        raise NotFoundError(f"item {item_code} has no approved textile spec on {day}")
    return tc.decorate_spec(db, row)


def spec_history(db: Database, item_code: str) -> list[Row]:
    """Every version for an item, oldest first -- the design lineage."""
    item = get_item(db, item_code)
    rows = db.query(
        "SELECT s.*, i.code AS item_code FROM textile_specs s"
        " JOIN items i ON i.id = s.item_id WHERE s.item_id = ? ORDER BY s.version",
        (item["id"],),
    )
    return [tc.decorate_spec(db, row) for row in rows]


def compare_specs(db: Database, first_code: str, second_code: str) -> Row:
    """Field-by-field deltas between two specs (second minus first)."""
    first, second = get_spec(db, first_code), get_spec(db, second_code)
    numeric = (
        "gsm",
        "thread_count",
        "max_temp_c",
        "ph_max_tenths",
        "max_shrinkage_bps",
        "min_colourfastness_tenths",
        "min_tensile_newtons",
        "expected_life_washes",
    )
    fibres = sorted(set(first["blend"]) | set(second["blend"]))
    return {
        "first": first_code,
        "second": second_code,
        "same_item": first["item_id"] == second["item_id"],
        "weave": (first["weave"], second["weave"]),
        "deltas": {name: int(second[name]) - int(first[name]) for name in numeric},
        "fibre_deltas_bps": {
            f: int(second["blend"].get(f, 0)) - int(first["blend"].get(f, 0)) for f in fibres
        },
        "finishes_added": sorted(set(second["finishes"]) - set(first["finishes"])),
        "finishes_removed": sorted(set(first["finishes"]) - set(second["finishes"])),
    }


def spec_coverage(db: Database, as_of: str | None = None) -> list[Row]:
    """Active items and whether an approved spec covers them on a date."""
    day = (v.parse_date(as_of, "as of") if as_of else date.today()).isoformat()
    return db.query(
        "SELECT i.code AS item_code, i.category, i.wash_program,"
        " s.code AS spec_code, s.version AS spec_version"
        " FROM items i LEFT JOIN textile_specs s ON s.item_id = i.id"
        " AND s.status IN ('approved', 'superseded') AND s.effective_from <= ?"
        " AND (s.effective_to IS NULL OR s.effective_to >= ?)"
        " WHERE i.status = 'active' ORDER BY i.code",
        (day, day),
    )


def uncovered_items(db: Database, as_of: str | None = None) -> list[Row]:
    return [row for row in spec_coverage(db, as_of) if row["spec_code"] is None]


_CLONE_OVERRIDES = frozenset(
    {
        "blend",
        "weave",
        "gsm",
        "thread_count",
        "finishes",
        "max_temp_c",
        "ph_min_tenths",
        "ph_max_tenths",
        "chlorine_allowed",
        "peroxide_allowed",
        "max_alkali_ml_per_kg",
        "max_duration_minutes",
        "mechanical_limit",
        "max_shrinkage_bps",
        "min_colourfastness_tenths",
        "min_tensile_newtons",
        "expected_life_washes",
        "notes",
    }
)


@mutation
def clone_spec(
    db: Database,
    actor: str,
    code: str,
    source_code: str,
    effective_from: str,
    **overrides: object,
) -> Row:
    """Draft the next version from an existing spec plus named changes.

    Design iteration usually changes one property -- a heavier cloth,
    a new finish -- and retyping the other twenty fields invites the
    accidental change nobody reviewed. Unknown override names fail
    loudly rather than being silently dropped.
    """
    unknown = set(overrides) - _CLONE_OVERRIDES
    if unknown:
        raise ValidationError(f"unknown spec override(s): {', '.join(sorted(unknown))}")
    source = get_spec(db, source_code)
    values: dict[str, object] = {
        "blend": source["blend_text"],
        "weave": source["weave"],
        "gsm": source["gsm"],
        "thread_count": source["thread_count"],
        "finishes": ",".join(source["finishes"]),
        "max_temp_c": source["max_temp_c"],
        "ph_min_tenths": source["ph_min_tenths"],
        "ph_max_tenths": source["ph_max_tenths"],
        "chlorine_allowed": bool(source["chlorine_allowed"]),
        "peroxide_allowed": bool(source["peroxide_allowed"]),
        "max_alkali_ml_per_kg": source["max_alkali_ml_per_kg"],
        "max_duration_minutes": source["max_duration_minutes"],
        "mechanical_limit": source["mechanical_limit"],
        "max_shrinkage_bps": source["max_shrinkage_bps"],
        "min_colourfastness_tenths": source["min_colourfastness_tenths"],
        "min_tensile_newtons": source["min_tensile_newtons"],
        "expected_life_washes": source["expected_life_washes"],
        "notes": source["notes"],
    }
    values.update(overrides)

    def text(name: str) -> str:
        value = values[name]
        if not isinstance(value, str):
            raise ValidationError(f"spec override {name} must be text")
        return value

    def number(name: str) -> int:
        value = values[name]
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValidationError(f"spec override {name} must be a whole number")
        return value

    def flag(name: str) -> bool:
        value = values[name]
        if not isinstance(value, bool):
            raise ValidationError(f"spec override {name} must be true or false")
        return value

    return add_spec(
        db,
        actor,
        code,
        str(source["item_code"]),
        text("blend"),
        text("weave"),
        number("gsm"),
        effective_from,
        thread_count=number("thread_count"),
        finishes=text("finishes"),
        max_temp_c=number("max_temp_c"),
        ph_min_tenths=number("ph_min_tenths"),
        ph_max_tenths=number("ph_max_tenths"),
        chlorine_allowed=flag("chlorine_allowed"),
        peroxide_allowed=flag("peroxide_allowed"),
        max_alkali_ml_per_kg=number("max_alkali_ml_per_kg"),
        max_duration_minutes=number("max_duration_minutes"),
        mechanical_limit=text("mechanical_limit"),
        max_shrinkage_bps=number("max_shrinkage_bps"),
        min_colourfastness_tenths=number("min_colourfastness_tenths"),
        min_tensile_newtons=number("min_tensile_newtons"),
        expected_life_washes=number("expected_life_washes"),
        notes=text("notes"),
    )


def spec_timeline(db: Database, item_code: str, as_of: str | None = None) -> Row:
    """Approved-spec coverage over time: gaps where no spec was in force."""
    history = [
        row for row in spec_history(db, item_code) if row["status"] in ("approved", "superseded")
    ]
    day = v.parse_date(as_of, "as of") if as_of else date.today()
    gaps: list[Row] = []
    covered_days = 0
    cursor: date | None = None
    for row in history:
        start = date.fromisoformat(str(row["effective_from"]))
        end = date.fromisoformat(str(row["effective_to"])) if row["effective_to"] else day
        end = min(end, day)
        if cursor is not None and start > cursor + timedelta(days=1):
            gaps.append(
                {
                    "from": (cursor + timedelta(days=1)).isoformat(),
                    "to": (start - timedelta(days=1)).isoformat(),
                    "days": (start - cursor).days - 1,
                }
            )
        if end >= start:
            covered_days += (end - start).days + 1
        cursor = max(cursor, end) if cursor else end
    return {
        "item_code": item_code,
        "versions": len(history),
        "covered_days": covered_days,
        "gaps": gaps,
        "gap_days": sum(int(gap["days"]) for gap in gaps),
        "current_code": history[-1]["code"] if history else None,
    }


def items_by_fibre(db: Database, fibre: str, minimum_bps: int = 1) -> list[Row]:
    """Approved specs containing a fibre at or above a share."""
    fibre = v.require_choice(fibre, tc.FIBRES, "fibre")
    v.require_int(minimum_bps, "minimum bps", 1, 10000)
    return db.query(
        "SELECT s.code AS spec_code, i.code AS item_code, f.percent_bps"
        " FROM textile_spec_fibres f JOIN textile_specs s ON s.id = f.spec_id"
        " JOIN items i ON i.id = s.item_id"
        " WHERE s.status = 'approved' AND f.fibre = ? AND f.percent_bps >= ?"
        " ORDER BY f.percent_bps DESC, s.code",
        (fibre, minimum_bps),
    )


def blend_exposure(db: Database, as_of: str | None = None) -> list[Row]:
    """Stock-weighted fibre exposure across covered items.

    Purchasing cares about the blend of what is actually on shelves,
    not the average spec: each covered item contributes its stock
    pieces times its fibre shares, so a cotton price move can be
    sized against the fleet it touches.
    """
    day = (v.parse_date(as_of, "as of") if as_of else date.today()).isoformat()
    rows = db.query(
        "SELECT f.fibre, SUM(sb.quantity) AS pieces,"
        " SUM(sb.quantity * f.percent_bps) AS weighted"
        " FROM textile_specs s JOIN textile_spec_fibres f ON f.spec_id = s.id"
        " JOIN stock_balances sb ON sb.item_id = s.item_id"
        " WHERE s.status IN ('approved', 'superseded') AND s.effective_from <= ?"
        " AND (s.effective_to IS NULL OR s.effective_to >= ?)"
        " GROUP BY f.fibre ORDER BY weighted DESC",
        (day, day),
    )
    total = sum(int(r["weighted"]) for r in rows)
    return [
        {
            "fibre": r["fibre"],
            "stock_pieces": int(r["pieces"]),
            "exposure_bps": tc.share_bps(int(r["weighted"]), total),
        }
        for r in rows
    ]
