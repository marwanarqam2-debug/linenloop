"""Laboratory gates: shrinkage, colourfastness, strength, weight.

Each test measures one property against the tolerance on the spec it
gates, and the verdict is computed at recording time -- never typed
in -- with signed headroom so "passed by how much" survives. Tests
may pin to a wash batch (the item must actually be in that batch),
which turns a lab result into evidence about a specific load. Trends
fit a least-squares slope per 30 days so slow drift towards a
tolerance is visible before it becomes a failure.
"""

from __future__ import annotations

from datetime import date

from linenloop import textile_common as tc
from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.items import get_item
from linenloop.laundry import get_batch
from linenloop.records import ensure_new_code, fetch_by_code, list_coded

# GSM tolerance: measured weight within five percent of spec.
_GSM_TOLERANCE_BPS = 500


def _gate(spec: Row, kind: str, values: dict[str, int | None]) -> tuple[str, int]:
    """Verdict and signed headroom for one measurement against its spec."""
    if kind == "shrinkage":
        warp, weft = values["shrinkage_warp_bps"], values["shrinkage_weft_bps"]
        if warp is None or weft is None:
            raise ValidationError("a shrinkage test needs warp and weft measurements")
        headroom = int(spec["max_shrinkage_bps"]) - max(abs(warp), abs(weft))
    elif kind == "colourfastness":
        grade = values["colourfastness_tenths"]
        if grade is None:
            raise ValidationError("a colourfastness test needs a grade")
        headroom = grade - int(spec["min_colourfastness_tenths"])
    elif kind == "tensile":
        newtons = values["tensile_newtons"]
        if newtons is None:
            raise ValidationError("a tensile test needs a strength in newtons")
        headroom = newtons - int(spec["min_tensile_newtons"])
    else:  # gsm
        measured = values["measured_gsm"]
        if measured is None:
            raise ValidationError("a gsm test needs a measured weight")
        deviation = tc.share_bps(abs(measured - int(spec["gsm"])), int(spec["gsm"]))
        headroom = _GSM_TOLERANCE_BPS - deviation
    return ("pass" if headroom >= 0 else "fail"), headroom


@mutation
def record_lab_test(
    db: Database,
    actor: str,
    code: str,
    spec_code: str,
    test_kind: str,
    tested_on: str,
    sample_size: int = 1,
    batch_code: str | None = None,
    shrinkage_warp_bps: int | None = None,
    shrinkage_weft_bps: int | None = None,
    colourfastness_tenths: int | None = None,
    tensile_newtons: int | None = None,
    measured_gsm: int | None = None,
    lab: str = "",
    notes: str = "",
) -> Row:
    code = v.require_code(code, "lab test code")
    ensure_new_code(db, "textile_lab_tests", code, "lab test")
    spec = tc.spec_row(db, spec_code)
    if spec["status"] not in ("approved", "superseded"):
        raise StateError(f"spec {spec_code} is {spec['status']}; lab gates need approval")
    kind = v.require_choice(test_kind, tc.LAB_KINDS, "test kind")
    day = v.parse_date(tested_on, "tested on")
    values: dict[str, int | None] = {
        "shrinkage_warp_bps": _bounded(shrinkage_warp_bps, "warp shrinkage bps", -2000, 2000),
        "shrinkage_weft_bps": _bounded(shrinkage_weft_bps, "weft shrinkage bps", -2000, 2000),
        "colourfastness_tenths": _bounded(colourfastness_tenths, "colourfastness", 10, 50),
        "tensile_newtons": _bounded(tensile_newtons, "tensile newtons", 1, 5000),
        "measured_gsm": _bounded(measured_gsm, "measured gsm", 10, 2000),
    }
    verdict, headroom = _gate(spec, kind, values)
    batch_id: int | None = None
    if batch_code:
        batch = get_batch(db, batch_code)
        in_batch = db.query_one(
            "SELECT quantity FROM wash_lines WHERE batch_id = ? AND item_id = ?",
            (batch["id"], spec["item_id"]),
        )
        if in_batch is None:
            raise ConflictError(
                f"item {spec['item_code']} is not in batch {batch_code};"
                " a batch-pinned test must measure that load"
            )
        batch_id = int(batch["id"])
    cursor = db.execute(
        "INSERT INTO textile_lab_tests (code, spec_id, batch_id, test_kind, tested_on,"
        " sample_size, shrinkage_warp_bps, shrinkage_weft_bps, colourfastness_tenths,"
        " tensile_newtons, measured_gsm, verdict, headroom, lab, notes, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            spec["id"],
            batch_id,
            kind,
            day.isoformat(),
            v.require_int(sample_size, "sample size", 1, 10000),
            values["shrinkage_warp_bps"],
            values["shrinkage_weft_bps"],
            values["colourfastness_tenths"],
            values["tensile_newtons"],
            values["measured_gsm"],
            verdict,
            headroom,
            v.optional_text(lab, "lab", 100),
            v.optional_text(notes, "notes"),
            actor,
            utc_now(),
        ),
    )
    test_id = int(cursor.lastrowid or 0)
    db.audit(
        actor,
        "textile.lab_test",
        "textile_lab_test",
        test_id,
        {"code": code, "kind": kind, "verdict": verdict},
    )
    return get_lab_test(db, code)


def _bounded(value: int | None, field: str, low: int, high: int) -> int | None:
    return None if value is None else v.require_int(value, field, low, high)


def get_lab_test(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        "SELECT t.*, s.code AS spec_code, i.code AS item_code, b.code AS batch_code"
        " FROM textile_lab_tests t JOIN textile_specs s ON s.id = t.spec_id"
        " JOIN items i ON i.id = s.item_id"
        " LEFT JOIN wash_batches b ON b.id = t.batch_id WHERE t.code = ?",
        code,
        "lab test",
        "lab test code",
    )


def list_lab_tests(
    db: Database,
    spec_code: str | None = None,
    test_kind: str | None = None,
    verdict: str | None = None,
    limit: int = 500,
) -> list[Row]:
    verdict = v.check_listing(limit, verdict, ("pass", "fail"))
    if test_kind is not None:
        test_kind = v.require_choice(test_kind, tc.LAB_KINDS, "test kind")
    spec_id = int(tc.spec_row(db, spec_code)["id"]) if spec_code else None
    return list_coded(
        db,
        "textile_lab_tests",
        limit,
        ("spec_id", spec_id),
        ("test_kind", test_kind),
        ("verdict", verdict),
    )


def _metric(spec: Row, row: Row) -> float:
    """The single number a trend tracks for each test kind."""
    kind = str(row["test_kind"])
    if kind == "shrinkage":
        return float(max(abs(int(row["shrinkage_warp_bps"])), abs(int(row["shrinkage_weft_bps"]))))
    if kind == "colourfastness":
        return float(row["colourfastness_tenths"])
    if kind == "tensile":
        return float(row["tensile_newtons"])
    return float(tc.share_bps(abs(int(row["measured_gsm"]) - int(spec["gsm"])), int(spec["gsm"])))


def lab_trend(db: Database, spec_code: str, test_kind: str) -> Row:
    """Slope, pass rate and headroom drift for one spec and test kind."""
    spec = tc.spec_row(db, spec_code)
    kind = v.require_choice(test_kind, tc.LAB_KINDS, "test kind")
    rows = db.query(
        "SELECT * FROM textile_lab_tests WHERE spec_id = ? AND test_kind = ?"
        " ORDER BY tested_on, id",
        (spec["id"], kind),
    )
    if not rows:
        raise StateError(f"spec {spec_code} has no {kind} lab tests yet")
    points = [(date.fromisoformat(str(r["tested_on"])), _metric(spec, r)) for r in rows]
    slope = tc.trend_slope_per_30d(points)
    passed = sum(1 for r in rows if r["verdict"] == "pass")
    latest = rows[-1]
    return {
        "spec_code": spec_code,
        "test_kind": kind,
        "tests": len(rows),
        "passed": passed,
        "pass_rate_bps": tc.share_bps(passed, len(rows)),
        "latest_verdict": latest["verdict"],
        "latest_on": latest["tested_on"],
        "latest_metric": points[-1][1],
        "latest_headroom": latest["headroom"],
        "mean_metric": round(sum(p[1] for p in points) / len(points), 2),
        "slope_per_30d": slope,
        "direction": tc.trend_direction(kind, slope),
        "projected_metric_90d": round(points[-1][1] + slope * 3, 2),
    }


def batch_gate(db: Database, batch_code: str) -> Row:
    """Release gate for a batch from its pinned lab tests.

    No tests is a warning, not a pass: an unmeasured load has not
    earned release, but the absence is an operator gap rather than a
    measured failure.
    """
    batch = get_batch(db, batch_code)
    rows = db.query(
        "SELECT t.code, t.test_kind, t.verdict, t.headroom, s.code AS spec_code"
        " FROM textile_lab_tests t JOIN textile_specs s ON s.id = t.spec_id"
        " WHERE t.batch_id = ? ORDER BY t.tested_on, t.id",
        (batch["id"],),
    )
    failed = [r for r in rows if r["verdict"] == "fail"]
    verdict = "fail" if failed else ("pass" if rows else "warn")
    return {
        "batch_code": batch_code,
        "verdict": verdict,
        "tests": len(rows),
        "failed": len(failed),
        "results": rows,
    }


def lab_summary(db: Database, item_code: str | None = None) -> list[Row]:
    """Pass rates per spec and kind, worst first -- where cloth drifts."""
    item_id = None
    if item_code:
        item_id = int(get_item(db, item_code)["id"])
    return db.query(
        "SELECT s.code AS spec_code, i.code AS item_code, t.test_kind,"
        " COUNT(*) AS tests, SUM(t.verdict = 'pass') AS passed,"
        " CAST(ROUND(10000.0 * SUM(t.verdict = 'pass') / COUNT(*)) AS INTEGER)"
        " AS pass_rate_bps, MIN(t.headroom) AS worst_headroom, MAX(t.tested_on) AS latest_on"
        " FROM textile_lab_tests t JOIN textile_specs s ON s.id = t.spec_id"
        " JOIN items i ON i.id = s.item_id"
        " WHERE (? IS NULL OR s.item_id = ?)"
        " GROUP BY s.id, t.test_kind ORDER BY pass_rate_bps, s.code, t.test_kind",
        (item_id, item_id),
    )


def lab_alerts(db: Database) -> list[Row]:
    """Spec/kind pairs whose latest test failed or trend is worsening."""
    pairs = db.query(
        "SELECT DISTINCT s.code AS spec_code, t.test_kind FROM textile_lab_tests t"
        " JOIN textile_specs s ON s.id = t.spec_id ORDER BY s.code, t.test_kind"
    )
    alerts: list[Row] = []
    for pair in pairs:
        trend = lab_trend(db, str(pair["spec_code"]), str(pair["test_kind"]))
        if trend["latest_verdict"] == "fail" or trend["direction"] == "worsening":
            alerts.append(
                {
                    **trend,
                    "reason": "latest_fail"
                    if trend["latest_verdict"] == "fail"
                    else "worsening_trend",
                }
            )
    return alerts


def retest_due(db: Database, as_of: str | None = None, within_days: int = 90) -> list[Row]:
    """Approved specs missing a lab kind recently -- stale evidence.

    A spec approved a year ago with no shrinkage test since is a
    claim, not a measurement; never-tested kinds report ``never``.
    """
    v.require_int(within_days, "within days", 1, 3650)
    day = v.parse_date(as_of, "as of") if as_of else date.today()
    rows: list[Row] = []
    specs = db.query(
        "SELECT s.code AS spec_code, i.code AS item_code FROM textile_specs s"
        " JOIN items i ON i.id = s.item_id WHERE s.status = 'approved' ORDER BY s.code"
    )
    for spec in specs:
        for kind in tc.LAB_KINDS:
            latest = db.query_one(
                "SELECT MAX(t.tested_on) AS latest FROM textile_lab_tests t"
                " JOIN textile_specs s ON s.id = t.spec_id"
                " WHERE s.code = ? AND t.test_kind = ?",
                (spec["spec_code"], kind),
            )
            last = latest["latest"] if latest else None
            age = (day - date.fromisoformat(str(last))).days if last else None
            if age is None or age > within_days:
                rows.append(
                    {
                        "spec_code": spec["spec_code"],
                        "item_code": spec["item_code"],
                        "test_kind": kind,
                        "last_tested_on": last,
                        "age_days": age,
                        "state": "never" if age is None else "stale",
                    }
                )
    return rows


def headroom_distribution(db: Database, test_kind: str) -> Row:
    """How close lab results sit to their tolerance, in four bands."""
    kind = v.require_choice(test_kind, tc.LAB_KINDS, "test kind")
    rows = db.query("SELECT verdict, headroom FROM textile_lab_tests WHERE test_kind = ?", (kind,))
    bands = {"failed": 0, "tight": 0, "comfortable": 0, "wide": 0}
    for row in rows:
        headroom = int(row["headroom"])
        if row["verdict"] == "fail":
            bands["failed"] += 1
        elif headroom <= 10:
            bands["tight"] += 1
        elif headroom <= 50:
            bands["comfortable"] += 1
        else:
            bands["wide"] += 1
    return {"test_kind": kind, "tests": len(rows), **bands}


def lab_failures_by_spec(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Failing lab tests per spec in a period, worst first."""
    start, end = v.parse_period(period_start, period_end)
    return db.query(
        "SELECT s.code AS spec_code, i.code AS item_code, t.test_kind,"
        " COUNT(*) AS failures, MIN(t.headroom) AS worst_headroom"
        " FROM textile_lab_tests t JOIN textile_specs s ON s.id = t.spec_id"
        " JOIN items i ON i.id = s.item_id"
        " WHERE t.verdict = 'fail' AND t.tested_on BETWEEN ? AND ?"
        " GROUP BY s.id, t.test_kind ORDER BY failures DESC, s.code",
        (start.isoformat(), end.isoformat()),
    )
