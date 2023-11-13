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

from linenloop import textile_common as tc
from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError
from linenloop.items import WASH_PROGRAMS
from linenloop.records import ensure_new_code, list_coded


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
