"""Wash programmes as chemistry, and their compatibility with cloth.

A wash program name (``whites_hot``) says nothing about whether a
particular sheet survives it. A programme here is the physical recipe
-- temperature, pH, duration, mechanical action, chemical doses --
and a compatibility check measures that recipe against a spec's
limits, persisting every violation with its severity so a cleared
(or refused) pairing can be re-derived later. Previewing is free;
checking writes the record.
"""

from __future__ import annotations

from datetime import date

from linenloop import textile_common as tc
from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import NotFoundError, StateError
from linenloop.items import WASH_PROGRAMS
from linenloop.laundry import get_batch
from linenloop.records import ensure_new_code, fetch_by_code, list_coded
from linenloop.textile_specs import current_spec, get_spec


@mutation
def add_programme(
    db: Database,
    actor: str,
    code: str,
    name: str,
    wash_program: str,
    temp_c: int,
    ph_tenths: int,
    duration_minutes: int = 45,
    mechanical_action: str = "normal",
    chemicals: str = "",
) -> Row:
    code = v.require_code(code, "programme code")
    ensure_new_code(db, "textile_programmes", code, "wash programme")
    doses = tc.parse_chemicals(chemicals)
    cursor = db.execute(
        "INSERT INTO textile_programmes (code, name, wash_program, temp_c, ph_tenths,"
        " duration_minutes, mechanical_action, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            v.require_text(name, "name"),
            v.require_choice(wash_program, WASH_PROGRAMS, "wash program"),
            tc.require_temp_c(temp_c),
            tc.require_ph_tenths(ph_tenths, "pH tenths"),
            v.require_int(duration_minutes, "duration minutes", 1, 240),
            v.require_choice(mechanical_action, tc.MECHANICAL_LEVELS, "mechanical action"),
            actor,
            utc_now(),
        ),
    )
    programme_id = int(cursor.lastrowid or 0)
    for kind, dose in doses.items():
        db.execute(
            "INSERT INTO textile_programme_chemicals"
            " (programme_id, chemical_kind, dose_ml_per_kg) VALUES (?, ?, ?)",
            (programme_id, kind, dose),
        )
    db.audit(actor, "textile.programme_add", "textile_programme", programme_id, {"code": code})
    return get_programme(db, code)


def get_programme(db: Database, code: str) -> Row:
    return tc.decorate_programme(db, tc.programme_row(db, code))


def list_programmes(
    db: Database,
    wash_program: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, tc.PROGRAMME_STATUSES)
    if wash_program is not None:
        wash_program = v.require_choice(wash_program, WASH_PROGRAMS, "wash program")
    rows = list_coded(
        db, "textile_programmes", limit, ("wash_program", wash_program), ("status", status)
    )
    return [tc.decorate_programme(db, row) for row in rows]


@mutation
def retire_programme(db: Database, actor: str, code: str) -> Row:
    programme = tc.programme_row(db, code)
    if programme["status"] == "retired":
        raise StateError(f"programme {code} is already retired")
    db.execute("UPDATE textile_programmes SET status = 'retired' WHERE id = ?", (programme["id"],))
    db.audit(
        actor, "textile.programme_retire", "textile_programme", int(programme["id"]), {"code": code}
    )
    return get_programme(db, code)


def _band(excess: float, major_at: float, critical_at: float) -> str:
    if excess >= critical_at:
        return "critical"
    return "major" if excess >= major_at else "minor"


def evaluate(spec: Row, programme: Row, chemicals: dict[str, int]) -> list[Row]:
    """Pure rule evaluation: programme recipe against spec limits.

    Severity scales with how far past the limit the recipe sits, so a
    degree over is a warning an operator may accept while fifteen
    degrees over -- or chlorine on cloth that forbids it -- fails.
    """
    violations: list[Row] = []

    def add(rule: str, severity: str, observed: float, limit: float, detail: str) -> None:
        violations.append(
            {
                "rule": rule,
                "severity": severity,
                "observed_value": float(observed),
                "limit_value": float(limit),
                "detail": detail,
            }
        )

    temp_excess = int(programme["temp_c"]) - int(spec["max_temp_c"])
    if temp_excess > 0:
        add(
            "temperature",
            _band(temp_excess, 8, 15),
            programme["temp_c"],
            spec["max_temp_c"],
            f"{temp_excess}C over the spec maximum",
        )
    ph = int(programme["ph_tenths"])
    if ph > int(spec["ph_max_tenths"]):
        add(
            "ph_high",
            _band(ph - int(spec["ph_max_tenths"]), 10, 20),
            ph / 10,
            int(spec["ph_max_tenths"]) / 10,
            "wash liquor more alkaline than spec allows",
        )
    if ph < int(spec["ph_min_tenths"]):
        add(
            "ph_low",
            _band(int(spec["ph_min_tenths"]) - ph, 10, 20),
            ph / 10,
            int(spec["ph_min_tenths"]) / 10,
            "wash liquor more acidic than spec allows",
        )
    if chemicals.get("chlorine_bleach", 0) > 0 and not spec["chlorine_allowed"]:
        add(
            "chlorine",
            "critical",
            chemicals["chlorine_bleach"],
            0,
            "chlorine bleach on cloth that forbids it",
        )
    if chemicals.get("peroxide_bleach", 0) > 0 and not spec["peroxide_allowed"]:
        add(
            "peroxide",
            "major",
            chemicals["peroxide_bleach"],
            0,
            "peroxide bleach on cloth that forbids it",
        )
    alkali = chemicals.get("alkali", 0)
    if alkali > int(spec["max_alkali_ml_per_kg"]):
        excess = alkali - int(spec["max_alkali_ml_per_kg"])
        add(
            "alkali_dose",
            _band(excess, 10, 25),
            alkali,
            spec["max_alkali_ml_per_kg"],
            "alkali dose above the spec maximum",
        )
    action = tc.MECHANICAL_LEVELS.index(str(programme["mechanical_action"]))
    limit = tc.MECHANICAL_LEVELS.index(str(spec["mechanical_limit"]))
    if action > limit:
        add(
            "mechanical_action",
            "critical" if action - limit == 2 else "major",
            action,
            limit,
            f"{programme['mechanical_action']} action on {spec['mechanical_limit']}-limit cloth",
        )
    duration_excess = int(programme["duration_minutes"]) - int(spec["max_duration_minutes"])
    if duration_excess > 0:
        add(
            "duration",
            _band(duration_excess, 20, 45),
            programme["duration_minutes"],
            spec["max_duration_minutes"],
            "programme runs longer than spec allows",
        )
    return violations


def preview_compatibility(db: Database, spec_code: str, programme_code: str) -> Row:
    spec, programme = get_spec(db, spec_code), get_programme(db, programme_code)
    violations = evaluate(spec, programme, programme["chemicals"])
    severities = [str(item["severity"]) for item in violations]
    return {
        "spec_code": spec_code,
        "programme_code": programme_code,
        "verdict": tc.verdict_for(severities),
        "worst_severity": tc.worst_severity(severities),
        "violations": violations,
    }


@mutation
def check_compatibility(
    db: Database,
    actor: str,
    code: str,
    spec_code: str,
    programme_code: str,
    on: str | None = None,
) -> Row:
    """Persist a compatibility check and its violations."""
    code = v.require_code(code, "check code")
    ensure_new_code(db, "textile_compatibility_checks", code, "compatibility check")
    spec = tc.spec_row(db, spec_code)
    if spec["status"] not in ("approved", "superseded"):
        raise StateError(f"spec {spec_code} is {spec['status']}; checks need an approved spec")
    programme = get_programme(db, programme_code)
    if programme["status"] != "active":
        raise StateError(f"programme {programme_code} is retired")
    violations = evaluate(spec, programme, programme["chemicals"])
    severities = [str(item["severity"]) for item in violations]
    checked_on = v.parse_date(on, "checked on") if on else date.today()
    cursor = db.execute(
        "INSERT INTO textile_compatibility_checks (code, spec_id, programme_id, verdict,"
        " violation_count, worst_severity, checked_on, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            spec["id"],
            programme["id"],
            tc.verdict_for(severities),
            len(violations),
            tc.worst_severity(severities),
            checked_on.isoformat(),
            actor,
            utc_now(),
        ),
    )
    check_id = int(cursor.lastrowid or 0)
    for item in violations:
        db.execute(
            "INSERT INTO textile_compatibility_violations"
            " (check_id, rule, severity, observed_value, limit_value, detail)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                check_id,
                item["rule"],
                item["severity"],
                item["observed_value"],
                item["limit_value"],
                item["detail"],
            ),
        )
    db.audit(
        actor,
        "textile.check",
        "textile_check",
        check_id,
        {"code": code, "verdict": tc.verdict_for(severities)},
    )
    return get_check(db, code)


def get_check(db: Database, code: str) -> Row:
    row = fetch_by_code(
        db,
        "SELECT c.*, s.code AS spec_code, p.code AS programme_code"
        " FROM textile_compatibility_checks c"
        " JOIN textile_specs s ON s.id = c.spec_id"
        " JOIN textile_programmes p ON p.id = c.programme_id WHERE c.code = ?",
        code,
        "compatibility check",
        "check code",
    )
    row["violations"] = db.query(
        "SELECT rule, severity, observed_value, limit_value, detail"
        " FROM textile_compatibility_violations WHERE check_id = ?"
        " ORDER BY CASE severity WHEN 'critical' THEN 0 WHEN 'major' THEN 1 ELSE 2 END, rule",
        (row["id"],),
    )
    return row


def list_checks(
    db: Database,
    verdict: str | None = None,
    spec_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    verdict = v.check_listing(limit, verdict, ("pass", "warn", "fail"))
    spec_id = int(tc.spec_row(db, spec_code)["id"]) if spec_code else None
    rows = list_coded(
        db, "textile_compatibility_checks", limit, ("verdict", verdict), ("spec_id", spec_id)
    )
    for row in rows:
        row["violations"] = db.query(
            "SELECT rule, severity FROM textile_compatibility_violations WHERE check_id = ?",
            (row["id"],),
        )
    return rows


def compatibility_matrix(db: Database) -> list[Row]:
    """Every approved spec against every active programme, unpersisted."""
    specs = db.query("SELECT * FROM textile_specs WHERE status = 'approved' ORDER BY code")
    programmes = list_programmes(db, status="active")
    matrix: list[Row] = []
    for spec in specs:
        for programme in programmes:
            violations = evaluate(spec, programme, programme["chemicals"])
            severities = [str(item["severity"]) for item in violations]
            matrix.append(
                {
                    "spec_code": spec["code"],
                    "programme_code": programme["code"],
                    "verdict": tc.verdict_for(severities),
                    "worst_severity": tc.worst_severity(severities),
                    "violation_count": len(violations),
                }
            )
    return matrix


def batch_compatibility(db: Database, batch_code: str, as_of: str | None = None) -> list[Row]:
    """Check a real batch's items against programmes for its wash program.

    An item with no approved spec is itself a major violation: the
    plant is washing cloth nobody has characterised.
    """
    batch = get_batch(db, batch_code)
    programmes = list_programmes(db, wash_program=str(batch["program"]), status="active")
    if not programmes:
        raise StateError(f"no active textile programme describes {batch['program']}")
    lines = db.query(
        "SELECT i.code AS item_code, wl.quantity FROM wash_lines wl"
        " JOIN items i ON i.id = wl.item_id WHERE wl.batch_id = ? ORDER BY i.code",
        (batch["id"],),
    )
    rows: list[Row] = []
    for line in lines:
        for programme in programmes:
            try:
                spec = current_spec(db, str(line["item_code"]), as_of)
            except NotFoundError:  # missing spec is data here, not a failure
                rows.append(
                    {
                        "item_code": line["item_code"],
                        "quantity": line["quantity"],
                        "programme_code": programme["code"],
                        "spec_code": None,
                        "verdict": "fail",
                        "worst_severity": "major",
                        "violations": [{"rule": "missing_spec", "severity": "major"}],
                    }
                )
                continue
            violations = evaluate(spec, programme, programme["chemicals"])
            severities = [str(item["severity"]) for item in violations]
            rows.append(
                {
                    "item_code": line["item_code"],
                    "quantity": line["quantity"],
                    "programme_code": programme["code"],
                    "spec_code": spec["code"],
                    "verdict": tc.verdict_for(severities),
                    "worst_severity": tc.worst_severity(severities),
                    "violations": violations,
                }
            )
    return rows


_SEVERITY_SCORE = {"minor": 1, "major": 3, "critical": 9}


def rank_programmes(db: Database, spec_code: str) -> list[Row]:
    """Active programmes for a spec, safest first.

    Ranking is by verdict, then severity-weighted violation score,
    then temperature -- the order an operator choosing a programme
    for unfamiliar cloth actually wants.
    """
    spec = get_spec(db, spec_code)
    rows: list[Row] = []
    for programme in list_programmes(db, status="active"):
        violations = evaluate(spec, programme, programme["chemicals"])
        severities = [str(item["severity"]) for item in violations]
        rows.append(
            {
                "programme_code": programme["code"],
                "wash_program": programme["wash_program"],
                "temp_c": programme["temp_c"],
                "verdict": tc.verdict_for(severities),
                "worst_severity": tc.worst_severity(severities),
                "violation_count": len(violations),
                "severity_score": sum(_SEVERITY_SCORE[s] for s in severities),
            }
        )
    rank = {"pass": 0, "warn": 1, "fail": 2}
    return sorted(
        rows,
        key=lambda r: (
            rank[str(r["verdict"])],
            int(r["severity_score"]),
            int(r["temp_c"]),
            str(r["programme_code"]),
        ),
    )


def chemical_summary(db: Database) -> list[Row]:
    """Total chemical load per active programme, heaviest first."""
    rows = []
    for programme in list_programmes(db, status="active"):
        chemicals = programme["chemicals"]
        rows.append(
            {
                "programme_code": programme["code"],
                "wash_program": programme["wash_program"],
                "chemical_kinds": len(chemicals),
                "total_dose_ml_per_kg": sum(chemicals.values()),
                "alkali_ml_per_kg": chemicals.get("alkali", 0),
                "bleach": (
                    "chlorine"
                    if "chlorine_bleach" in chemicals
                    else "peroxide"
                    if "peroxide_bleach" in chemicals
                    else "none"
                ),
            }
        )
    return sorted(rows, key=lambda r: (-int(r["total_dose_ml_per_kg"]), str(r["programme_code"])))


def programme_usage(db: Database) -> list[Row]:
    """Wash batches per wash program against described programmes.

    A wash program running batches with no described programme is
    chemistry nobody has written down -- the gap this report sizes.
    """
    return db.query(
        "SELECT b.program AS wash_program, COUNT(*) AS batches,"
        " SUM(b.status = 'done') AS done_batches,"
        " (SELECT COUNT(*) FROM textile_programmes p"
        "  WHERE p.wash_program = b.program AND p.status = 'active')"
        " AS described_programmes"
        " FROM wash_batches b GROUP BY b.program ORDER BY batches DESC, b.program"
    )


def dosing_comparison(db: Database, programme_code: str) -> list[Row]:
    """Programme chemical doses against the plant dosing rules.

    Dosing rules price consumables per wash program; where a rule's
    consumable name matches a programme chemical kind, the doses
    should agree, and disagreement means one record is stale.
    """
    programme = get_programme(db, programme_code)
    rules = db.query(
        "SELECT c.code AS consumable_code, c.name, r.quantity_per_kg"
        " FROM dosing_rules r JOIN consumables c ON c.id = r.consumable_id"
        " WHERE r.program = ? ORDER BY c.code",
        (programme["wash_program"],),
    )
    rows: list[Row] = []
    for rule in rules:
        kind = str(rule["name"]).strip().lower().replace(" ", "_")
        dose = programme["chemicals"].get(kind)
        rows.append(
            {
                **rule,
                "chemical_kind": kind,
                "programme_dose_ml_per_kg": dose,
                "agrees": dose == int(rule["quantity_per_kg"]),
            }
        )
    return rows
