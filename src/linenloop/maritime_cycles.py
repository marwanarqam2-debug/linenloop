"""Depot cycles: the sleeper set exchange at a depot.

A cycle's required sets snapshot the service's active carriages at
planning, so a carriage entering maintenance tomorrow does not
rewrite today's requirement. The depot's daily set capacity is
reserved by planned cycles. A cycle delivers sets, collects the
used sets back, and closes with shortfall (required but not
delivered) and loss (delivered but not collected) named separately
and charged exactly. The grouped rail list lives here beside the
cycle entity it mostly reads.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.maritime_common import (
    audit,
    change_status,
    create_row,
    get_row,
    list_rows,
    require_count,
    stamp,
)
from linenloop.maritime_rail import (
    CARRIAGE_SELECT,
    CARRIAGE_STATUSES,
    DEPOT_SELECT,
    DEPOT_STATUSES,
    SERVICE_SELECT,
    SERVICE_STATUSES,
    depot_detail,
    get_carriage,
    get_depot,
    get_sleeper_service,
    require_active_depot,
    service_detail,
)

_CYCLE_SELECT = (
    "SELECT x.*, s.code AS service_code, s.operator, d.code AS depot_code"
    " FROM maritime_depot_cycles x"
    " JOIN maritime_sleeper_services s ON s.id = x.service_id"
    " JOIN maritime_rail_depots d ON d.id = x.depot_id"
)
CYCLE_STATUSES = ("planned", "delivered", "collected", "closed", "cancelled")
_CYCLE_TRANSITIONS = {
    "planned": ("delivered", "cancelled"),
    "delivered": ("collected",),
    "collected": ("closed",),
    "closed": (),
    "cancelled": (),
}


@mutation
def plan_depot_cycle(
    db: Database,
    actor: str,
    code: str,
    service_code: str,
    cycle_date: str,
    depot_code: str | None = None,
) -> Row:
    """Plan one depot exchange, reserving the depot's daily capacity.

    Required sets snapshot the active carriages at planning. The
    depot defaults to the service's home depot; naming another is
    explicit, because a cycle worked at the wrong depot is a lorry
    journey nobody planned.
    """
    code = v.require_code(code, "depot cycle code")
    service = get_sleeper_service(db, service_code)
    if service["status"] != "active":
        raise StateError(f"sleeper service {service_code} is retired")
    depot = require_active_depot(db, depot_code or str(service["depot_code"]))
    day = v.parse_date(cycle_date, "cycle date")
    detail = service_detail(db, service_code)
    required = int(detail["sets_per_cycle"])
    if required == 0:
        raise ConflictError(f"service {service_code} has no active carriages; nothing to exchange")
    duplicate = db.query_one(
        "SELECT code FROM maritime_depot_cycles WHERE service_id = ?"
        " AND cycle_date = ? AND status <> 'cancelled'",
        (service["id"], day.isoformat()),
    )
    if duplicate:
        raise ConflictError(
            f"service {service_code} already holds cycle {duplicate['code']} on {day.isoformat()}"
        )
    reserved = db.query_one(
        "SELECT COALESCE(SUM(sets_required), 0) AS reserved"
        " FROM maritime_depot_cycles WHERE depot_id = ? AND cycle_date = ?"
        " AND status IN ('planned', 'delivered', 'collected', 'closed')",
        (depot["id"], day.isoformat()),
    )
    already = int(reserved["reserved"]) if reserved else 0
    capacity = int(depot["capacity_sets_per_day"])
    if already + required > capacity:
        raise ConflictError(
            f"depot {depot['code']} capacity {capacity} sets on {day.isoformat()} "
            f"already reserves {already}; cycle of {required} does not fit"
        )
    create_row(
        db,
        actor,
        "maritime_depot_cycles",
        "maritime_depot_cycle",
        "depot cycle",
        {
            "code": code,
            "service_id": service["id"],
            "depot_id": depot["id"],
            "cycle_date": day.isoformat(),
            "sets_required": required,
            "sets_delivered": 0,
            "sets_collected": 0,
            "shortfall_sets": 0,
            "lost_sets": 0,
            "charge_cents": 0,
            "status": "planned",
            "created_by": actor,
            "created_at": stamp(),
            "closed_by": "",
            "closed_on": "",
        },
        {"code": code, "service": service_code, "sets_required": required},
    )
    return get_depot_cycle(db, code)


def get_depot_cycle(db: Database, code: str) -> Row:
    return get_row(db, _CYCLE_SELECT, code, "depot cycle")


def list_rail(
    db: Database,
    kind: str | None = None,
    code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> Row | list[Row]:
    """Depots, sleeper services, carriages or depot cycles, by ``kind``."""
    chosen = v.require_choice(kind or "cycle", ("depot", "service", "carriage", "cycle"), "kind")
    if chosen == "depot":
        if code:
            return depot_detail(db, code)
        cleaned = v.check_listing(limit, status, DEPOT_STATUSES)
        return list_rows(db, DEPOT_SELECT, "x.code", limit, ("x.status", cleaned))
    if chosen == "service":
        if code:
            return service_detail(db, code)
        cleaned_s = v.check_listing(limit, status, SERVICE_STATUSES)
        return list_rows(db, SERVICE_SELECT, "x.code", limit, ("x.status", cleaned_s))
    if chosen == "carriage":
        if code:
            return get_carriage(db, code)
        cleaned_c = v.check_listing(limit, status, CARRIAGE_STATUSES)
        return list_rows(db, CARRIAGE_SELECT, "x.code", limit, ("x.status", cleaned_c))
    if code:
        return get_depot_cycle(db, code)
    cleaned_y = v.check_listing(limit, status, CYCLE_STATUSES)
    return list_rows(db, _CYCLE_SELECT, "x.cycle_date, x.code", limit, ("x.status", cleaned_y))


@mutation
def advance_depot_cycle(
    db: Database,
    actor: str,
    code: str,
    status: str,
    sets_delivered: int | None = None,
    sets_collected: int | None = None,
    on: str | None = None,
) -> Row:
    """Deliver, collect and close a depot cycle with exact counts."""
    cycle = get_depot_cycle(db, code)
    target = v.require_choice(status, CYCLE_STATUSES, "status")
    if target == "delivered":
        if sets_delivered is None:
            raise ValidationError("delivery needs --sets-delivered")
        delivered = require_count(sets_delivered, "sets delivered")
        if delivered > int(cycle["sets_required"]):
            raise ValidationError(
                f"sets delivered ({delivered}) exceed required ({cycle['sets_required']})"
            )
        change_status(
            db,
            actor,
            "maritime_depot_cycles",
            "maritime_depot_cycle",
            "depot cycle",
            cycle,
            code,
            target,
            _CYCLE_TRANSITIONS,
        )
        db.execute(
            "UPDATE maritime_depot_cycles SET sets_delivered = ? WHERE id = ?",
            (delivered, cycle["id"]),
        )
        audit(
            db,
            actor,
            "maritime_depot_cycle.deliver",
            "maritime_depot_cycle",
            int(cycle["id"]),
            {"code": code, "sets_delivered": delivered},
        )
        return get_depot_cycle(db, code)
    if target == "collected":
        if sets_collected is None:
            raise ValidationError("collection needs --sets-collected")
        collected = require_count(sets_collected, "sets collected")
        if collected > int(cycle["sets_delivered"]):
            raise ValidationError(
                f"sets collected ({collected}) exceed delivered ({cycle['sets_delivered']})"
            )
        change_status(
            db,
            actor,
            "maritime_depot_cycles",
            "maritime_depot_cycle",
            "depot cycle",
            cycle,
            code,
            target,
            _CYCLE_TRANSITIONS,
        )
        db.execute(
            "UPDATE maritime_depot_cycles SET sets_collected = ? WHERE id = ?",
            (collected, cycle["id"]),
        )
        audit(
            db,
            actor,
            "maritime_depot_cycle.collect",
            "maritime_depot_cycle",
            int(cycle["id"]),
            {"code": code, "sets_collected": collected},
        )
        return get_depot_cycle(db, code)
    if sets_delivered is not None or sets_collected is not None:
        raise ValidationError("set counts are recorded at delivery and collection")
    change_status(
        db,
        actor,
        "maritime_depot_cycles",
        "maritime_depot_cycle",
        "depot cycle",
        cycle,
        code,
        target,
        _CYCLE_TRANSITIONS,
    )
    if target == "closed":
        if not on:
            raise ValidationError("closing a cycle needs --on (the close date)")
        closed_on = v.parse_date(on, "closed on")
        if closed_on.isoformat() < str(cycle["cycle_date"]):
            raise ValidationError("closed on must not precede the cycle date")
        service = get_sleeper_service(db, str(cycle["service_code"]))
        shortfall = max(int(cycle["sets_required"]) - int(cycle["sets_delivered"]), 0)
        lost = max(int(cycle["sets_delivered"]) - int(cycle["sets_collected"]), 0)
        charge = int(cycle["sets_delivered"]) * int(service["unit_price_cents"]) + lost * int(
            service["replacement_cents"]
        )
        db.execute(
            "UPDATE maritime_depot_cycles SET shortfall_sets = ?, lost_sets = ?,"
            " charge_cents = ?, closed_by = ?, closed_on = ? WHERE id = ?",
            (shortfall, lost, charge, actor, closed_on.isoformat(), cycle["id"]),
        )
        audit(
            db,
            actor,
            "maritime_depot_cycle.close",
            "maritime_depot_cycle",
            int(cycle["id"]),
            {"code": code, "shortfall_sets": shortfall, "lost_sets": lost, "charge_cents": charge},
        )
    return get_depot_cycle(db, code)


def depot_day(db: Database, depot_code: str, on: str) -> dict[str, object]:
    """One depot day: reserved sets against stated capacity."""
    depot = get_depot(db, depot_code)
    day = v.parse_date(on, "depot date").isoformat()
    row = db.query_one(
        "SELECT COUNT(*) AS cycles,"
        " COALESCE(SUM(sets_required), 0) AS sets_required,"
        " COALESCE(SUM(sets_delivered), 0) AS sets_delivered"
        " FROM maritime_depot_cycles WHERE depot_id = ? AND cycle_date = ?"
        " AND status <> 'cancelled'",
        (depot["id"], day),
    )
    capacity = int(depot["capacity_sets_per_day"])
    required = int(row["sets_required"]) if row else 0
    return {
        "depot_code": depot_code,
        "on": day,
        "capacity_sets": capacity,
        "sets_required": required,
        "headroom_sets": capacity - required,
        "cycles": int(row["cycles"]) if row else 0,
        "sets_delivered": int(row["sets_delivered"]) if row else 0,
        "over_capacity": required > capacity,
    }


__all__ = [
    "CYCLE_STATUSES",
    "advance_depot_cycle",
    "depot_day",
    "get_depot_cycle",
    "list_rail",
    "plan_depot_cycle",
]
