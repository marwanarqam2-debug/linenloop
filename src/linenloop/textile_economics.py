"""Repair-versus-replace economics on remaining wash life.

The naive comparison -- repair cost against replacement price --
always favours repair, because it ignores that the repaired piece is
old. Here both options are priced over the same horizon, the washes
the piece has left: repair costs its bench bill now, replacement
costs the new piece minus the discounted residual value of the life
beyond the horizon. Within five percent of replacement value the
answer is honestly ``marginal``; the bench, not the spreadsheet,
should decide those.
"""

from __future__ import annotations

from datetime import date

from linenloop import textile_common as tc
from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import NotFoundError, StateError, ValidationError
from linenloop.items import get_item
from linenloop.records import ensure_new_code, fetch_by_code, list_coded
from linenloop.repairs import get_repair_order, list_repair_lines
from linenloop.textile_specs import current_spec

RECOMMENDATIONS = ("repair", "marginal", "replace")
_MARGINAL_BPS = 500  # within 5% of replacement value: bench decides


def assess_values(
    repair_cost_cents: int,
    replacement_cents: int,
    age_washes: int,
    expected_life_washes: int,
    discount_bps: int = 800,
    washes_per_year: int = 52,
) -> Row:
    """Pure assessment arithmetic, shared by recording and break-even."""
    v.require_int(repair_cost_cents, "repair cost cents", 0, 100000000)
    v.require_int(replacement_cents, "replacement cents", 1, 100000000)
    v.require_int(age_washes, "age washes", 0, 100000)
    v.require_int(expected_life_washes, "expected life washes", 1, 1000)
    v.require_int(discount_bps, "discount bps", 0, 5000)
    v.require_int(washes_per_year, "washes per year", 1, 366)
    remaining = max(expected_life_washes - age_washes, 0)
    npv_replace = tc.replacement_npv_cents(
        replacement_cents, expected_life_washes, remaining, discount_bps, washes_per_year
    )
    saving = npv_replace - repair_cost_cents
    band = replacement_cents * _MARGINAL_BPS // 10000
    if remaining == 0 or repair_cost_cents >= replacement_cents:
        recommendation = "replace"
    elif saving > band:
        recommendation = "repair"
    elif saving < -band:
        recommendation = "replace"
    else:
        recommendation = "marginal"
    return {
        "remaining_washes": remaining,
        "npv_repair_cents": repair_cost_cents,
        "npv_replace_cents": npv_replace,
        "saving_cents": saving,
        "recommendation": recommendation,
        "repair_per_wash_cents": _ceil_div(repair_cost_cents, remaining),
        "replacement_per_wash_cents": _ceil_div(replacement_cents, expected_life_washes),
        "life_used_bps": tc.share_bps(min(age_washes, expected_life_washes), expected_life_washes),
    }


def _ceil_div(amount: int, divisor: int) -> int | None:
    return -(-amount // divisor) if divisor > 0 else None


def break_even_repair_cents(
    replacement_cents: int,
    age_washes: int,
    expected_life_washes: int,
    discount_bps: int = 800,
    washes_per_year: int = 52,
) -> Row:
    """The most a repair may cost before replacement wins outright."""
    values = assess_values(
        0, replacement_cents, age_washes, expected_life_washes, discount_bps, washes_per_year
    )
    return {
        "break_even_cents": values["npv_replace_cents"],
        "remaining_washes": values["remaining_washes"],
        "replacement_per_wash_cents": values["replacement_per_wash_cents"],
    }


def _expected_life(db: Database, item_code: str, supplied: int | None, on: str) -> int:
    """Explicit value, else approved spec, else piece life rule, else refuse."""
    if supplied is not None:
        return v.require_int(supplied, "expected life washes", 1, 1000)
    try:
        return int(current_spec(db, item_code, on)["expected_life_washes"])
    except NotFoundError:
        pass
    row = db.query_one(
        "SELECT r.max_washes FROM piece_life_rules r JOIN items i ON i.id = r.item_id"
        " WHERE i.code = ?",
        (item_code,),
    )
    if row is not None and row["max_washes"] is not None:
        return int(row["max_washes"])
    raise ValidationError(
        f"no expected life for {item_code}: pass one, approve a spec, or set a life rule"
    )


@mutation
def assess_repair(
    db: Database,
    actor: str,
    code: str,
    item_code: str | None = None,
    repair_cost_cents: int | None = None,
    age_washes: int | None = None,
    expected_life_washes: int | None = None,
    replacement_cents: int | None = None,
    piece_tag: str | None = None,
    repair_order_code: str | None = None,
    discount_bps: int = 800,
    washes_per_year: int = 52,
    on: str | None = None,
) -> Row:
    """Record an assessment, deriving inputs from piece/repair records.

    A piece tag supplies item and wash age; a repair order supplies
    the observed unit repair cost for the item. Explicit arguments
    always win over derived ones, and the stored row keeps the inputs
    so the recommendation can be re-derived.
    """
    code = v.require_code(code, "assessment code")
    ensure_new_code(db, "textile_repair_assessments", code, "repair assessment")
    assessed_on = v.parse_date(on, "assessed on") if on else date.today()
    piece_id: int | None = None
    if piece_tag:
        piece = db.query_one(
            "SELECT p.*, i.code AS item_code FROM pieces p"
            " JOIN items i ON i.id = p.item_id WHERE p.tag = ?",
            (piece_tag,),
        )
        if piece is None:
            raise NotFoundError(f"no such piece: {piece_tag}")
        piece_id = int(piece["id"])
        item_code = item_code or str(piece["item_code"])
        if age_washes is None:
            age_washes = int(piece["wash_count"])
    if not item_code:
        raise ValidationError("an assessment needs an item or a piece tag")
    item = get_item(db, item_code)
    order_id: int | None = None
    if repair_order_code:
        order = get_repair_order(db, repair_order_code)
        order_id = int(order["id"])
        if repair_cost_cents is None:
            lines = [
                line
                for line in list_repair_lines(db, repair_order_code)
                if line["item_code"] == item_code
            ]
            if not lines or lines[0]["unit_repair_cents"] is None:
                raise StateError(
                    f"repair order {repair_order_code} has no repaired {item_code}"
                    " line to price from"
                )
            repair_cost_cents = int(lines[0]["unit_repair_cents"])
    if repair_cost_cents is None:
        raise ValidationError("an assessment needs a repair cost or a repair order")
    if age_washes is None:
        raise ValidationError("an assessment needs an age in washes or a piece tag")
    life = _expected_life(db, item_code, expected_life_washes, assessed_on.isoformat())
    replacement = (
        replacement_cents if replacement_cents is not None else int(item["replacement_cents"])
    )
    values = assess_values(
        repair_cost_cents, replacement, age_washes, life, discount_bps, washes_per_year
    )
    cursor = db.execute(
        "INSERT INTO textile_repair_assessments (code, item_id, piece_id, repair_order_id,"
        " age_washes, expected_life_washes, remaining_washes, repair_cost_cents,"
        " replacement_cents, discount_bps, washes_per_year, npv_repair_cents,"
        " npv_replace_cents, saving_cents, recommendation, assessed_on, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            item["id"],
            piece_id,
            order_id,
            age_washes,
            life,
            values["remaining_washes"],
            repair_cost_cents,
            replacement,
            discount_bps,
            washes_per_year,
            values["npv_repair_cents"],
            values["npv_replace_cents"],
            values["saving_cents"],
            values["recommendation"],
            assessed_on.isoformat(),
            actor,
            utc_now(),
        ),
    )
    assessment_id = int(cursor.lastrowid or 0)
    db.audit(
        actor,
        "textile.assess",
        "textile_assessment",
        assessment_id,
        {"code": code, "recommendation": values["recommendation"]},
    )
    return get_assessment(db, code)


def get_assessment(db: Database, code: str) -> Row:
    row = fetch_by_code(
        db,
        "SELECT a.*, i.code AS item_code, p.tag AS piece_tag, o.code AS repair_order_code"
        " FROM textile_repair_assessments a JOIN items i ON i.id = a.item_id"
        " LEFT JOIN pieces p ON p.id = a.piece_id"
        " LEFT JOIN repair_orders o ON o.id = a.repair_order_id WHERE a.code = ?",
        code,
        "repair assessment",
        "assessment code",
    )
    values = assess_values(
        int(row["repair_cost_cents"]),
        int(row["replacement_cents"]),
        int(row["age_washes"]),
        int(row["expected_life_washes"]),
        int(row["discount_bps"]),
        int(row["washes_per_year"]),
    )
    row.update(
        {
            key: values[key]
            for key in ("repair_per_wash_cents", "replacement_per_wash_cents", "life_used_bps")
        }
    )
    return row


def list_assessments(
    db: Database,
    item_code: str | None = None,
    recommendation: str | None = None,
    limit: int = 500,
) -> list[Row]:
    recommendation = v.check_listing(limit, recommendation, RECOMMENDATIONS)
    item_id = int(get_item(db, item_code)["id"]) if item_code else None
    return list_coded(
        db,
        "textile_repair_assessments",
        limit,
        ("item_id", item_id),
        ("recommendation", recommendation),
    )


def fleet_economics(db: Database, item_code: str, as_of: str | None = None) -> Row:
    """Piece ages, repair history and replacement liability for an item."""
    item = get_item(db, item_code)
    day = (v.parse_date(as_of, "as of") if as_of else date.today()).isoformat()
    life: int | None
    try:
        life = _expected_life(db, item_code, None, day)
    except ValidationError:
        life = None
    pieces = db.query_one(
        "SELECT COUNT(*) AS pieces, COALESCE(AVG(wash_count), 0) AS avg_washes,"
        " COALESCE(MAX(wash_count), 0) AS max_washes,"
        " SUM(CASE WHEN ? IS NOT NULL AND wash_count >= ? THEN 1 ELSE 0 END) AS beyond_life"
        " FROM pieces WHERE item_id = ? AND status != 'retired'",
        (life, life, item["id"]),
    )
    repairs = db.query_one(
        "SELECT COALESCE(SUM(rl.repaired_quantity), 0) AS repaired,"
        " COALESCE(SUM(rl.condemned_quantity), 0) AS condemned,"
        " COALESCE(SUM(rl.parts_cents), 0) AS parts_cents,"
        " COALESCE(SUM(rl.labour_minutes), 0) AS labour_minutes"
        " FROM repair_lines rl WHERE rl.item_id = ?",
        (item["id"],),
    )
    pieces = pieces or {"pieces": 0, "avg_washes": 0, "max_washes": 0, "beyond_life": 0}
    repairs = repairs or {"repaired": 0, "condemned": 0, "parts_cents": 0, "labour_minutes": 0}
    beyond = int(pieces["beyond_life"] or 0)
    inspected = int(repairs["repaired"]) + int(repairs["condemned"])
    return {
        "item_code": item_code,
        "expected_life_washes": life,
        "pieces": int(pieces["pieces"]),
        "avg_washes": round(float(pieces["avg_washes"]), 1),
        "max_washes": int(pieces["max_washes"]),
        "beyond_life": beyond,
        "replacement_liability_cents": beyond * int(item["replacement_cents"]),
        "repaired": int(repairs["repaired"]),
        "condemned": int(repairs["condemned"]),
        "condemned_bps": tc.share_bps(int(repairs["condemned"]), inspected),
        "parts_cents": int(repairs["parts_cents"]),
        "labour_minutes": int(repairs["labour_minutes"]),
    }


def sensitivity(
    repair_cost_cents: int,
    replacement_cents: int,
    age_washes: int,
    expected_life_washes: int,
) -> list[Row]:
    """Recommendation across discount rates -- how fragile the answer is.

    A recommendation that flips between 0% and 16% discounting is a
    judgement call wearing a spreadsheet; one that holds across the
    table can be delegated to the bench rule.
    """
    rows: list[Row] = []
    for discount_bps in (0, 400, 800, 1600):
        values = assess_values(
            repair_cost_cents,
            replacement_cents,
            age_washes,
            expected_life_washes,
            discount_bps=discount_bps,
        )
        rows.append(
            {
                "discount_bps": discount_bps,
                "npv_replace_cents": values["npv_replace_cents"],
                "saving_cents": values["saving_cents"],
                "recommendation": values["recommendation"],
            }
        )
    return rows


def assessment_summary(db: Database) -> Row:
    """Assessment counts and total identified saving by recommendation."""
    rows = db.query(
        "SELECT recommendation, COUNT(*) AS n, COALESCE(SUM(saving_cents), 0) AS saving"
        " FROM textile_repair_assessments GROUP BY recommendation"
    )
    by_recommendation = {
        str(r["recommendation"]): {"count": int(r["n"]), "saving_cents": int(r["saving"])}
        for r in rows
    }
    return {
        "total": sum(v["count"] for v in by_recommendation.values()),
        "by_recommendation": by_recommendation,
        "repair_saving_cents": by_recommendation.get("repair", {}).get("saving_cents", 0),
    }


def replacement_wave(db: Database, item_code: str, as_of: str | None = None) -> list[Row]:
    """Tagged pieces bucketed by life used, with replacement liability.

    A fleet bought in one bale ages in one wave; the buckets show
    whether replacement spend arrives smoothly or all in one quarter.
    """
    item = get_item(db, item_code)
    day = (v.parse_date(as_of, "as of") if as_of else date.today()).isoformat()
    try:
        life = _expected_life(db, item_code, None, day)
    except ValidationError:
        raise StateError(f"item {item_code} has no expected life to bucket against") from None
    rows = db.query(
        "SELECT wash_count FROM pieces WHERE item_id = ? AND status NOT IN ('lost', 'retired')",
        (item["id"],),
    )
    buckets = [
        ("0-49%", 0, 5000),
        ("50-74%", 5000, 7500),
        ("75-99%", 7500, 10000),
        ("100%+", 10000, None),
    ]
    result: list[Row] = []
    for label, low, high in buckets:
        count = 0
        for row in rows:
            used = tc.share_bps(int(row["wash_count"]), life)
            if used >= low and (high is None or used < high):
                count += 1
        result.append(
            {
                "bucket": label,
                "pieces": count,
                "liability_cents": count * int(item["replacement_cents"])
                if label == "100%+"
                else 0,
            }
        )
    return result


def repair_history_by_month(db: Database, item_code: str) -> list[Row]:
    """Repair bench outcomes per month for an item."""
    item = get_item(db, item_code)
    return db.query(
        "SELECT substr(o.created_at, 1, 7) AS month,"
        " SUM(rl.repaired_quantity) AS repaired,"
        " SUM(rl.condemned_quantity) AS condemned,"
        " SUM(rl.parts_cents) AS parts_cents,"
        " SUM(rl.labour_minutes) AS labour_minutes"
        " FROM repair_lines rl JOIN repair_orders o ON o.id = rl.order_id"
        " WHERE rl.item_id = ? GROUP BY month ORDER BY month",
        (item["id"],),
    )
