"""People command groups: staff, leave, training and rosters."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING, Any

from linenloop import leave, staff
from linenloop.cli import common as c
from linenloop.db import Database
from linenloop.money import parse_cents

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers


def _staff_add(db: Database, a: argparse.Namespace) -> tuple[Any, int]:
    return staff.add_staff(
        db,
        c.actor_from(a),
        a.code,
        a.name,
        a.role,
        plant_code=a.plant,
        email=a.email,
        phone=a.phone,
        employment_kind=a.employment_kind,
        hourly_rate_cents=parse_cents(a.hourly_rate, "hourly rate"),
        weekly_contract_minutes=a.weekly_minutes,
        annual_leave_days=a.leave_days,
        licence_class=a.licence_class,
        licence_expires_on=a.licence_expires,
        medical_expires_on=a.medical_expires,
        started_on=a.started,
    ), 0


def _expiring(db: Database, a: argparse.Namespace) -> tuple[Any, int]:
    rows = staff.expiring_credentials(db, a.as_of, a.within_days)
    # An expiry inside the window is a negative answer a scheduler can
    # alert on, exactly like a par shortage.
    return rows, 1 if rows else 0


def register(groups: SubParsers) -> None:
    _register_staff(groups)
    _register_leave(groups)
    _register_training(groups)


def _register_staff(groups: SubParsers) -> None:
    group = c.add_group(groups, "staff", "staff registry and credentials")
    c.leaf(
        group,
        "add",
        "add a staff member",
        _staff_add,
        c.required("--code"),
        c.required("--name"),
        c.required("--role"),
        "--plant",
        c.defaulted("--email", ""),
        c.defaulted("--phone", ""),
        c.defaulted("--employment-kind", "permanent"),
        c.defaulted("--hourly-rate", "0"),
        c.integer("--weekly-minutes", 2400),
        c.integer("--leave-days", 25),
        c.defaulted("--licence-class", ""),
        "--licence-expires",
        "--medical-expires",
        "--started",
    )
    c.leaf(
        group,
        "list",
        "list staff",
        lambda db, a: (staff.list_staff(db, a.role, a.plant, a.status, a.limit), 0),
        "--role",
        "--plant",
        "--status",
        c.integer("--limit", 500),
    )
    c.leaf(
        group,
        "show",
        "show one staff member",
        lambda db, a: (staff.get_staff(db, a.code), 0),
        "code",
    )
    c.register_status_verbs(
        group,
        "staff member",
        (("activate", "active"), ("suspend", "suspended")),
        lambda db, actor, code, status: staff.set_staff_status(db, actor, code, status),
    )
    c.leaf(
        group,
        "leave-employment",
        "record a staff member as left",
        lambda db, a: (staff.set_staff_status(db, c.actor_from(a), a.code, "left", a.on), 0),
        "code",
        "--on",
    )
    c.leaf(
        group,
        "renew-licence",
        "renew a driving licence (and optionally the medical)",
        lambda db, a: (
            staff.renew_licence(db, c.actor_from(a), a.code, a.licence_expires, a.medical_expires),
            0,
        ),
        "code",
        c.required("--licence-expires"),
        "--medical-expires",
    )
    c.leaf(
        group,
        "expiring",
        "licences and medicals expiring soon (exit 1 when any)",
        _expiring,
        c.required("--as-of"),
        c.integer("--within-days", 60),
    )
    c.leaf(
        group,
        "headcount",
        "headcount and contracted cost by plant and role",
        lambda db, a: (staff.headcount(db), 0),
    )


def _register_leave(groups: SubParsers) -> None:
    group = c.add_group(groups, "leave", "staff leave requests and balances")
    c.leaf(
        group,
        "request",
        "request leave for a staff member",
        lambda db, a: (
            leave.request_leave(db, c.actor_from(a), a.staff, a.kind, a.starts, a.ends, a.reason),
            0,
        ),
        c.required("--staff"),
        c.required("--kind"),
        c.required("--starts"),
        c.required("--ends"),
        c.defaulted("--reason", ""),
    )
    c.leaf(
        group,
        "list",
        "list leave records",
        lambda db, a: (leave.list_leave(db, a.staff, a.status, a.limit), 0),
        "--staff",
        "--status",
        c.integer("--limit", 500),
    )
    for verb, status in (("approve", "approved"), ("reject", "rejected"), ("cancel", "cancelled")):
        c.leaf(
            group,
            verb,
            f"mark leave {status}",
            lambda db, a, s=status: (leave.decide_leave(db, c.actor_from(a), a.id, s), 0),
            ("id", {"type": int}),
        )
    c.leaf(
        group,
        "balance",
        "annual leave allowance and remaining days",
        lambda db, a: (leave.leave_balance(db, a.staff, a.year), 0),
        c.required("--staff"),
        c.integer("--year"),
    )
    c.leaf(
        group,
        "calendar",
        "approved absences overlapping a window",
        lambda db, a: (leave.absence_calendar(db, a.starts, a.ends), 0),
        c.required("--starts"),
        c.required("--ends"),
    )


def _register_training(groups: SubParsers) -> None:
    from linenloop import training, training_reports

    group = c.add_group(groups, "training", "training courses and certification")
    c.leaf(
        group,
        "course-add",
        "add a training course",
        lambda db, a: (
            training.add_course(db, c.actor_from(a), a.code, a.name, a.validity_days, a.roles),
            0,
        ),
        c.required("--code"),
        c.required("--name"),
        ("--validity-days", {"type": int}),
        c.defaulted("--roles", ""),
    )
    c.leaf(
        group,
        "courses",
        "list training courses",
        lambda db, a: (training.list_courses(db, a.status), 0),
        "--status",
    )
    c.leaf(
        group,
        "course-retire",
        "retire a training course",
        lambda db, a: (training.retire_course(db, c.actor_from(a), a.code), 0),
        "code",
    )
    c.leaf(
        group,
        "record",
        "record a training completion",
        lambda db, a: (
            training.record_training(
                db, c.actor_from(a), a.staff, a.course, a.on, a.assessor, a.result
            ),
            0,
        ),
        c.required("--staff"),
        c.required("--course"),
        c.required("--on"),
        c.defaulted("--assessor", ""),
        c.defaulted("--result", "pass"),
    )
    c.leaf(
        group,
        "records",
        "list training records",
        lambda db, a: (training.list_records(db, a.staff, a.course, a.limit), 0),
        "--staff",
        "--course",
        c.integer("--limit", 500),
    )

    def compliance(db: Database, a: argparse.Namespace) -> tuple[Any, int]:
        rows = training_reports.compliance_matrix(db, a.as_of, a.plant)
        bad = [row for row in rows if row["state"] != "current"]
        return rows, 1 if bad else 0

    c.leaf(
        group,
        "compliance",
        "required-training matrix (exit 1 when anyone is missing or expired)",
        compliance,
        c.required("--as-of"),
        "--plant",
    )
    c.leaf(
        group,
        "summary",
        "compliance counts per plant",
        lambda db, a: (training_reports.compliance_summary(db, a.as_of), 0),
        c.required("--as-of"),
    )
    c.leaf(
        group,
        "expiring",
        "certifications expiring soon",
        lambda db, a: (training_reports.expiring_training(db, a.as_of, a.within_days), 0),
        c.required("--as-of"),
        c.integer("--within-days", 60),
    )
    c.leaf(
        group,
        "completion",
        "completion percent per course",
        lambda db, a: (training_reports.course_completion(db, a.as_of), 0),
        c.required("--as-of"),
    )
