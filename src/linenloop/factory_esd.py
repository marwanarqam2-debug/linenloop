"""ESD garment programmes and resistance testing.

An ESD garment protects electronics only while its fabric stays
dissipative: too conductive and it discharges, too resistive and
charge accumulates. The programme states the window in exact
integer ohms; each test records one garment's measured resistance
against the window in force, so the verdict can be recomputed
forever. A failing test quarantines the garment at once -- issued
or not, it leaves service -- and a later pass is what returns a
quarantined garment to stock. Retest due dates come from the
programme interval; a garment never tested is reported overdue,
because untested is not a neutral state for ESD.
"""

from __future__ import annotations

from datetime import timedelta

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.factory_common import (
    require_ohms,
    stamp,
)
from linenloop.factory_garments import get_garment
from linenloop.factory_programmes import get_programme
from linenloop.records import create_coded, fetch_coded_row, list_select

ESD_STATUSES = ("recorded", "void")

_SELECT = (
    "SELECT x.*, g.code AS garment_code FROM factory_esd_tests x"
    " JOIN factory_garments g ON g.id = x.garment_id"
)


@mutation
def add_esd_test(
    db: Database,
    actor: str,
    code: str,
    garment_code: str,
    tested_on: str,
    resistance_ohms: int,
    tester: str = "",
) -> Row:
    code = v.require_code(code, "ESD test code")
    tested = v.parse_date(tested_on, "tested on")
    resistance = require_ohms(resistance_ohms, "resistance ohms")
    garment = get_garment(db, garment_code)
    if not garment["esd_rated"]:
        raise ValidationError(f"garment {garment_code} is not ESD-rated; it is not tested")
    if garment["status"] in ("retired", "lost"):
        raise StateError(f"garment {garment_code} is {garment['status']}; it is not tested")
    programme = get_programme(db, str(garment["programme_code"]))
    low, high = int(programme["esd_min_ohms"]), int(programme["esd_max_ohms"])
    verdict = "pass" if low <= resistance <= high else "fail"
    next_due = tested + timedelta(days=int(programme["esd_interval_days"]))
    create_coded(
        db,
        actor,
        "factory_esd_tests",
        "factory_esd_test",
        "ESD test",
        {
            "code": code,
            "garment_id": int(garment["id"]),
            "tested_on": tested.isoformat(),
            "resistance_ohms": resistance,
            "min_ohms": low,
            "max_ohms": high,
            "verdict": verdict,
            "next_due_on": next_due.isoformat(),
            "tester": v.require_text(tester or actor, "tester", 60),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    # A failure quarantines at once; a pass returns a quarantined
    # garment to stock. An issued garment that passes stays issued.
    if verdict == "fail" and garment["status"] != "quarantined":
        db.execute(
            "UPDATE factory_garments SET status = 'quarantined' WHERE id = ?", (garment["id"],)
        )
    elif verdict == "pass" and garment["status"] == "quarantined":
        db.execute("UPDATE factory_garments SET status = 'in_stock' WHERE id = ?", (garment["id"],))
    result = get_esd_test(db, code)
    result["garment_status"] = str(get_garment(db, garment_code)["status"])
    return result


def get_esd_test(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "ESD test")


def list_esd_tests(
    db: Database, garment_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, ESD_STATUSES)
    return list_select(
        db,
        _SELECT,
        "x.tested_on, x.code",
        limit,
        ("g.code", garment_code or None),
        ("x.status", cleaned),
    )


def latest_esd_test(db: Database, garment_id: int) -> Row | None:
    """The most recent recorded test for one garment."""
    return db.query_one(
        "SELECT * FROM factory_esd_tests WHERE garment_id = ? AND status = 'recorded'"
        " ORDER BY tested_on DESC, id DESC LIMIT 1",
        (garment_id,),
    )


def esd_due(
    db: Database, as_of: str, within_days: int = 30, plant_code: str | None = None
) -> list[Row]:
    """ESD garments overdue or due a retest, worst first.

    A garment with no recorded test is overdue with an empty due
    date; retired and lost garments are out of the programme.
    """
    day = v.parse_date(as_of, "as of date")
    v.require_int(within_days, "within days", 0, 3650)
    # One query: each garment joined to its latest recorded test.
    garments = db.query(
        "SELECT g.code, p.code AS programme_code, t.verdict AS last_verdict,"
        " t.next_due_on FROM factory_garments g"
        " JOIN factory_programmes p ON p.id = g.programme_id"
        " LEFT JOIN factory_esd_tests t ON t.id = ("
        "  SELECT id FROM factory_esd_tests WHERE garment_id = g.id"
        "  AND status = 'recorded' ORDER BY tested_on DESC, id DESC LIMIT 1)"
        " JOIN factory_plants pl ON pl.id = p.plant_id"
        " WHERE g.esd_rated = 1 AND g.status NOT IN ('retired', 'lost')"
        " AND (? IS NULL OR pl.code = ?) ORDER BY g.code",
        (plant_code or None, plant_code or None),
    )
    rows: list[Row] = []
    for garment in garments:
        test = garment if garment["next_due_on"] else None
        if test is None:
            rows.append(
                {
                    "garment_code": str(garment["code"]),
                    "programme_code": str(garment["programme_code"]),
                    "last_verdict": "",
                    "next_due_on": "",
                    "days_left": -(10**6),
                    "overdue": True,
                }
            )
            continue
        due = v.parse_date(str(test["next_due_on"]), "next due on")
        days_left = (due - day).days
        if days_left <= within_days:
            rows.append(
                {
                    "garment_code": str(garment["code"]),
                    "programme_code": str(garment["programme_code"]),
                    "last_verdict": str(test["last_verdict"]),
                    "next_due_on": due.isoformat(),
                    "days_left": days_left,
                    "overdue": days_left < 0,
                }
            )
    rows.sort(key=lambda row: (int(row["days_left"]), str(row["garment_code"])))
    return rows
