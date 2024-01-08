"""Ward linen protocols: what each ward type must receive, and how.

A protocol binds a hospital/site and ward type to a wash program,
change frequency, turnaround ceiling and item requirements.
Enhanced protocols are the outbreak variant: thermal disinfection,
barrier handling and a per-kilogram surcharge."""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.healthcare_common import (
    STERILE_WARDS,
    WARD_TYPES,
    count_rows,
    insert_row,
    move_status,
    require_cents,
    require_count,
    require_flag,
    resolve_hospital,
    update_row,
    upsert_line,
)
from linenloop.items import WASH_PROGRAMS, get_item
from linenloop.records import ensure_new_code, fetch_by_code, list_select

PROTOCOL_STATUSES = ("draft", "active", "suspended", "retired")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
PROTOCOL_SELECT = (
    "SELECT p.*, cu.code AS customer_code, cu.name AS customer_name,"
    " s.code AS site_code,"
    " (SELECT COUNT(*) FROM protocol_requirements r WHERE r.protocol_id = p.id)"
    "   AS requirement_lines,"
    " (SELECT COALESCE(SUM(r.quantity_per_day * i.rental_cents), 0)"
    "   FROM protocol_requirements r JOIN items i ON i.id = r.item_id"
    "   WHERE r.protocol_id = p.id) AS estimated_daily_cents,"
    " (SELECT MAX(checked_at) FROM compliance_checks c WHERE c.protocol_id = p.id)"
    "   AS last_checked_at"
    " FROM ward_protocols p JOIN customers cu ON cu.id = p.customer_id"
    " LEFT JOIN customer_sites s ON s.id = p.site_id"
)


@mutation
def create_protocol(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    ward_type: str,
    name: str,
    required_program: str,
    bed_count: int,
    change_frequency_hours: int,
    max_turnaround_hours: int,
    effective_from: str,
    site_code: str | None = None,
    barrier_required: bool = False,
    sterile_required: bool = False,
    enhanced: bool = False,
    surcharge_cents_per_kg: int = 0,
    audit_interval_days: int = 30,
) -> Row:
    code = v.require_code(code, "protocol code")
    ward = v.require_choice(ward_type, WARD_TYPES, "ward type")
    program = v.require_choice(required_program, WASH_PROGRAMS, "wash program")
    barrier = require_flag(barrier_required, "barrier required")
    sterile = require_flag(sterile_required, "sterile required")
    enhanced_flag = require_flag(enhanced, "enhanced")
    if ward in STERILE_WARDS and not sterile:
        raise ValidationError(f"ward type {ward} requires sterile linen")
    if enhanced_flag and program != "thermal_disinfect":
        raise ValidationError("an enhanced protocol must require thermal_disinfect")
    if enhanced_flag and not barrier:
        raise ValidationError("an enhanced protocol must require barrier handling")
    if not enhanced_flag and surcharge_cents_per_kg:
        raise ValidationError("only an enhanced protocol carries a surcharge")
    customer, site = resolve_hospital(db, customer_code, site_code)
    ensure_new_code(db, "ward_protocols", code, "ward protocol")
    protocol_id = insert_row(
        db,
        "ward_protocols",
        {
            "code": code,
            "customer_id": int(customer["id"]),
            "site_id": int(site["id"]) if site else None,
            "ward_type": ward,
            "name": v.require_text(name, "name"),
            "required_program": program,
            "bed_count": require_count(bed_count, "bed count", 1, 100000),
            "change_frequency_hours": require_count(
                change_frequency_hours, "change frequency hours", 1, 720
            ),
            "max_turnaround_hours": require_count(
                max_turnaround_hours, "max turnaround hours", 1, 720
            ),
            "barrier_required": barrier,
            "sterile_required": sterile,
            "enhanced": enhanced_flag,
            "surcharge_cents_per_kg": require_cents(surcharge_cents_per_kg, "surcharge per kg"),
            "audit_interval_days": require_count(
                audit_interval_days, "audit interval days", 1, 365
            ),
            "effective_from": v.parse_date(effective_from, "effective from").isoformat(),
            "created_by": actor,
            "created_at": utc_now(),
        },
    )
    db.audit(actor, "protocol.create", "ward_protocol", protocol_id, {"code": code})
    return get_protocol(db, code)


def get_protocol(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, f"{PROTOCOL_SELECT} WHERE p.code = ?", code, "ward protocol", "protocol code"
    )


def list_protocols(
    db: Database,
    customer_code: str | None = None,
    ward_type: str | None = None,
    status: str | None = None,
    enhanced: bool | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, PROTOCOL_STATUSES)
    ward = v.require_choice(ward_type, WARD_TYPES, "ward type") if ward_type else None
    enhanced_value = None if enhanced is None else require_flag(enhanced, "enhanced")
    return list_select(
        db,
        PROTOCOL_SELECT,
        "cu.code, p.ward_type, p.code",
        limit,
        ("cu.code", customer_code),
        ("p.ward_type", ward),
        ("p.status", status),
        ("p.enhanced", enhanced_value),
    )


@mutation
def set_protocol_requirement(
    db: Database,
    actor: str,
    protocol_code: str,
    item_code: str,
    quantity_per_day: int,
    min_stock: int,
    sterile_item: bool = False,
) -> Row:
    """Set one item requirement; live protocols do not change shape."""
    protocol = get_protocol(db, protocol_code)
    if protocol["status"] not in ("draft", "suspended"):
        raise StateError(
            f"protocol {protocol_code} is {protocol['status']};"
            " requirements change while draft or suspended"
        )
    item = get_item(db, item_code)
    if item["status"] != "active":
        raise StateError(f"item {item_code} is {item['status']}")
    sterile = require_flag(sterile_item, "sterile item")
    if sterile and item["wash_program"] != "thermal_disinfect":
        raise ValidationError(
            f"sterile item {item_code} must wash on thermal_disinfect, not {item['wash_program']}"
        )
    upsert_line(
        db,
        "protocol_requirements",
        {"protocol_id": int(protocol["id"]), "item_id": int(item["id"])},
        {
            "quantity_per_day": require_count(quantity_per_day, "quantity per day", 1, 1000000),
            "min_stock": require_count(min_stock, "min stock", 0, 1000000),
            "sterile_item": sterile,
        },
    )
    db.audit(
        actor,
        "protocol.requirement",
        "ward_protocol",
        int(protocol["id"]),
        {"code": protocol_code, "item": item_code},
    )
    return get_protocol(db, protocol_code)


def list_protocol_requirements(db: Database, protocol_code: str) -> list[Row]:
    protocol = get_protocol(db, protocol_code)
    return db.query(
        "SELECT i.code AS item_code, i.name AS item_name, i.wash_program,"
        " r.quantity_per_day, r.min_stock, r.sterile_item,"
        " r.quantity_per_day * i.rental_cents AS daily_cents"
        " FROM protocol_requirements r JOIN items i ON i.id = r.item_id"
        " WHERE r.protocol_id = ? ORDER BY i.code",
        (protocol["id"],),
    )


def _activation_guards(db: Database, protocol: Row) -> None:
    if int(protocol["requirement_lines"]) == 0:
        raise StateError(f"protocol {protocol['code']} has no requirements; add lines first")
    if protocol["sterile_required"]:
        sterile_lines = count_rows(
            db,
            "SELECT COUNT(*) AS n FROM protocol_requirements"
            " WHERE protocol_id = ? AND sterile_item = 1",
            (protocol["id"],),
        )
        if sterile_lines == 0:
            raise StateError(
                f"protocol {protocol['code']} requires sterile linen"
                " but no requirement is marked sterile"
            )
    clash = db.query_one(
        "SELECT code FROM ward_protocols WHERE customer_id = ?"
        " AND COALESCE(site_id, 0) = COALESCE(?, 0) AND ward_type = ?"
        " AND enhanced = ? AND status = 'active' AND id != ?",
        (
            protocol["customer_id"],
            protocol["site_id"],
            protocol["ward_type"],
            protocol["enhanced"],
            protocol["id"],
        ),
    )
    if clash:
        raise ConflictError(
            f"protocol {clash['code']} already governs this ward scope;"
            " suspend or retire it before activating another"
        )


@mutation
def set_protocol_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, PROTOCOL_STATUSES, "status")
    protocol = get_protocol(db, code)
    if status == "active":
        _activation_guards(db, protocol)
    if status == "retired":
        open_outbreaks = count_rows(
            db,
            "SELECT COUNT(*) AS n FROM outbreaks WHERE enhanced_protocol_id = ?"
            " AND status IN ('declared', 'contained')",
            (protocol["id"],),
        )
        if open_outbreaks:
            raise ConflictError(f"protocol {code} is the enhanced protocol for an open outbreak")
    extra: dict[str, object] = {}
    if status == "active":
        extra["activated_at"] = utc_now()
    if status == "retired":
        extra["retired_at"] = utc_now()
    move_status(
        db,
        actor,
        "ward_protocols",
        "ward_protocol",
        protocol,
        status,
        _TRANSITIONS,
        "ward protocol",
        extra=extra,
    )
    return get_protocol(db, code)


def activate_protocol_for_outbreak(db: Database, actor: str, code: str) -> Row:
    """Activate (or confirm) an enhanced protocol inside an outbreak.

    Called by the outbreak module within its own transaction; the
    activation guards still run, so an enhanced protocol with no
    requirements cannot be switched on by declaring an outbreak.
    """
    protocol = get_protocol(db, code)
    if protocol["status"] == "active":
        return protocol
    if protocol["status"] == "retired":
        raise StateError(f"protocol {code} is retired")
    _activation_guards(db, protocol)
    update_row(
        db,
        "ward_protocols",
        int(protocol["id"]),
        {"status": "active", "activated_at": utc_now()},
    )
    db.audit(
        actor,
        "protocol.status",
        "ward_protocol",
        int(protocol["id"]),
        {"code": code, "from": protocol["status"], "to": "active", "reason": "outbreak"},
    )
    return get_protocol(db, code)
