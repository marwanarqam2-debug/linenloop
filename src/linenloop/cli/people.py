"""People command groups: staff, leave, training and rosters."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING, Any

from linenloop import staff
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
