"""Staff registry: the people who wash, drive, inspect and supervise.

A staff record carries what rostering and compliance need to decide
whether a person may do a job on a day: role, home plant, contracted
weekly minutes, hourly rate for overtime costing, and the expiry dates
of a driving licence and medical certificate for drivers. Leaving is a
status, not a deletion, because rosters, training and incidents keep
pointing at the person who did the work.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.plants import get_plant
from linenloop.records import check_transition, ensure_new_code, fetch_by_code

STAFF_ROLES = (
    "driver",
    "washer_operator",
    "finisher",
    "inspector",
    "supervisor",
    "mechanic",
    "office",
)
EMPLOYMENT_KINDS = ("permanent", "part_time", "agency", "contractor")
STAFF_STATUSES = ("active", "suspended", "left")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "left"),
    "suspended": ("active", "left"),
    "left": (),
}
# Roles that may not be rostered without a current licence and medical.
DRIVING_ROLES = ("driver",)


def _optional_date(value: str | None, field: str) -> str | None:
    return v.parse_date(value, field).isoformat() if value else None


@mutation
def add_staff(
    db: Database,
    actor: str,
    code: str,
    name: str,
    role: str,
    plant_code: str | None = None,
    email: str = "",
    phone: str = "",
    employment_kind: str = "permanent",
    hourly_rate_cents: int = 0,
    weekly_contract_minutes: int = 2400,
    annual_leave_days: int = 25,
    licence_class: str = "",
    licence_expires_on: str | None = None,
    medical_expires_on: str | None = None,
    started_on: str | None = None,
) -> Row:
    code = v.require_code(code, "staff code")
    role = v.require_choice(role, STAFF_ROLES, "role")
    licence_class = v.optional_text(licence_class, "licence class", 20).upper()
    if role in DRIVING_ROLES and not licence_class:
        raise ValidationError(f"a {role} needs a licence class")
    if licence_class and not licence_expires_on:
        raise ValidationError("a licence class needs its expiry date")
    started = _optional_date(started_on, "start date")
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else None
    ensure_new_code(db, "staff", code, "staff")
    cursor = db.execute(
        "INSERT INTO staff (code, name, role, plant_id, email, phone, employment_kind,"
        " hourly_rate_cents, weekly_contract_minutes, annual_leave_days, licence_class,"
        " licence_expires_on, medical_expires_on, started_on, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            v.require_text(name, "name"),
            role,
            plant_id,
            v.require_email(email),
            v.optional_text(phone, "phone", 50),
            v.require_choice(employment_kind, EMPLOYMENT_KINDS, "employment kind"),
            v.require_int(hourly_rate_cents, "hourly rate", 0, 1000000),
            v.require_int(weekly_contract_minutes, "weekly contract minutes", 0, 10080),
            v.require_int(annual_leave_days, "annual leave days", 0, 366),
            licence_class,
            _optional_date(licence_expires_on, "licence expiry"),
            _optional_date(medical_expires_on, "medical expiry"),
            started,
            utc_now(),
        ),
    )
    staff_id = int(cursor.lastrowid or 0)
    db.audit(actor, "staff.add", "staff", staff_id, {"code": code, "role": role})
    return get_staff(db, code)


def get_staff(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        "SELECT s.*, p.code AS plant_code FROM staff s"
        " LEFT JOIN plants p ON p.id = s.plant_id WHERE s.code = ?",
        code,
        "staff member",
        "staff code",
    )


def list_staff(
    db: Database,
    role: str | None = None,
    plant_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    if role is not None:
        role = v.require_choice(role, STAFF_ROLES, "role")
    if status is not None:
        status = v.require_choice(status, STAFF_STATUSES, "status")
    return db.query(
        "SELECT s.*, p.code AS plant_code FROM staff s"
        " LEFT JOIN plants p ON p.id = s.plant_id"
        " WHERE (? IS NULL OR s.role = ?) AND (? IS NULL OR p.code = ?)"
        " AND (? IS NULL OR s.status = ?) ORDER BY s.code LIMIT ?",
        (role, role, plant_code, plant_code, status, status, limit),
    )


@mutation
def set_staff_status(
    db: Database, actor: str, code: str, status: str, ended_on: str | None = None
) -> Row:
    status = v.require_choice(status, STAFF_STATUSES, "status")
    member = get_staff(db, code)
    current = str(member["status"])
    check_transition(current, status, _TRANSITIONS, "staff member", code)
    ended = _optional_date(ended_on, "end date")
    if status == "left":
        open_shifts = db.query_one(
            "SELECT COUNT(*) AS n FROM roster_shifts WHERE staff_id = ?"
            " AND status IN ('planned', 'confirmed') AND starts_at >= ?",
            (member["id"], utc_now()),
        )
        if open_shifts and int(open_shifts["n"]) > 0:
            raise ConflictError(
                f"{code} still has {open_shifts['n']} future roster shift(s);"
                " cancel or reassign them before recording them as left"
            )
        ended = ended or date.today().isoformat()
        if member["started_on"] and ended < str(member["started_on"]):
            raise ValidationError("end date must not be before the start date")
    db.execute(
        "UPDATE staff SET status = ?, ended_on = CASE WHEN ? = 'left' THEN ?"
        " WHEN ? = 'active' THEN NULL ELSE ended_on END WHERE id = ?",
        (status, status, ended, status, member["id"]),
    )
    db.audit(actor, "staff.status", "staff", int(member["id"]), {"from": current, "to": status})
    return get_staff(db, code)


@mutation
def renew_licence(
    db: Database,
    actor: str,
    code: str,
    licence_expires_on: str,
    medical_expires_on: str | None = None,
) -> Row:
    member = get_staff(db, code)
    if not member["licence_class"]:
        raise StateError(f"{code} holds no licence to renew")
    licence = v.parse_date(licence_expires_on, "licence expiry")
    if member["licence_expires_on"] and licence.isoformat() <= str(member["licence_expires_on"]):
        raise ValidationError("a renewal must expire after the current licence")
    medical = _optional_date(medical_expires_on, "medical expiry")
    db.execute(
        "UPDATE staff SET licence_expires_on = ?,"
        " medical_expires_on = COALESCE(?, medical_expires_on) WHERE id = ?",
        (licence.isoformat(), medical, member["id"]),
    )
    db.audit(actor, "staff.licence_renewed", "staff", int(member["id"]), {"code": code})
    return get_staff(db, code)


def credential_problems(member: Row, on: date) -> list[str]:
    """Why ``member`` may not drive on ``on``; empty means they may."""
    problems: list[str] = []
    if member["status"] != "active":
        problems.append(f"staff member is {member['status']}")
    if str(member["role"]) in DRIVING_ROLES:
        if not member["licence_class"]:
            problems.append("no licence class recorded")
        elif not member["licence_expires_on"] or str(member["licence_expires_on"]) < on.isoformat():
            problems.append(f"licence expired on {member['licence_expires_on']}")
        if not member["medical_expires_on"] or str(member["medical_expires_on"]) < on.isoformat():
            problems.append(f"medical certificate expired on {member['medical_expires_on']}")
    return problems


def expiring_credentials(db: Database, as_of: str, within_days: int = 60) -> list[Row]:
    """Licences and medicals expiring in the window, soonest first."""
    start = v.parse_date(as_of, "as-of date")
    v.require_int(within_days, "within days", 0, 3650)
    rows = db.query(
        "SELECT s.code AS staff_code, s.name, s.role, 'licence' AS credential,"
        " s.licence_expires_on AS expires_on FROM staff s"
        " WHERE s.status = 'active' AND s.licence_expires_on IS NOT NULL"
        " UNION ALL"
        " SELECT s.code, s.name, s.role, 'medical', s.medical_expires_on FROM staff s"
        " WHERE s.status = 'active' AND s.medical_expires_on IS NOT NULL"
        " ORDER BY expires_on, staff_code, credential"
    )
    horizon = date.fromordinal(start.toordinal() + within_days)
    result: list[Row] = []
    for row in rows:
        expires = date.fromisoformat(str(row["expires_on"]))
        if expires <= horizon:
            result.append({**row, "days_left": (expires - start).days})
    return result


def headcount(db: Database) -> list[Row]:
    """Active headcount and contracted minutes by plant and role."""
    return db.query(
        "SELECT COALESCE(p.code, '-') AS plant_code, s.role, COUNT(*) AS people,"
        " SUM(s.weekly_contract_minutes) AS weekly_minutes,"
        " SUM(s.hourly_rate_cents * s.weekly_contract_minutes) / 60 AS weekly_cost_cents"
        " FROM staff s LEFT JOIN plants p ON p.id = s.plant_id"
        " WHERE s.status = 'active' GROUP BY s.plant_id, s.role"
        " ORDER BY plant_code, s.role"
    )
