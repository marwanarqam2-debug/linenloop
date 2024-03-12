"""Cross-dock shipment flow: receive, stage, depart, hold, cancel.

Receipt is where lane capacity binds: pallets already on the lane
plus this shipment must fit, and an appointment-sourced shipment
cannot be received before its vehicle is unloading. Staging needs
every line accounted for (sorted + damaged = expected), departure
needs every sorted piece loaded and, for route-bound shipments,
the route vehicle inside its piece and weight capacity across all
shipments loading onto it. Dwell is stamped at departure against
the lane target; hold preserves the status it interrupted.
"""

from __future__ import annotations

from linenloop import crossdock, crossdock_sortation
from linenloop import supply_common as sc
from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.records import check_transition

ACTIONS = ("receive", "stage", "depart", "hold", "release", "cancel")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "expected": ("received", "cancelled"),
    "received": ("sorting", "held", "cancelled"),
    "sorting": ("staged", "held"),
    "staged": ("loading", "held"),
    "loading": ("departed", "held"),
    "held": ("received", "sorting", "staged", "loading"),
    "departed": (),
    "cancelled": (),
}
_TARGET = {
    "receive": "received",
    "stage": "staged",
    "depart": "departed",
    "hold": "held",
    "cancel": "cancelled",
}


def _check_route_capacity(db: Database, shipment: Row) -> None:
    if shipment["route_id"] is None:
        return
    route = db.query_one(
        "SELECT r.code, ve.capacity_pieces, ve.capacity_grams FROM routes r"
        " JOIN vehicles ve ON ve.id = r.vehicle_id WHERE r.id = ?",
        (shipment["route_id"],),
    )
    if route is None:
        return
    totals = db.query_one(
        "SELECT COALESCE(SUM(l.quantity_loaded), 0) AS pieces"
        " FROM crossdock_shipments sh"
        " LEFT JOIN crossdock_lines l ON l.shipment_id = sh.id"
        " WHERE sh.route_id = ? AND sh.status IN ('loading', 'departed')",
        (shipment["route_id"],),
    )
    pieces = int(totals["pieces"]) if totals else 0
    # Weight is per shipment, not per line, so it is summed separately.
    weighed = db.query_one(
        "SELECT COALESCE(SUM(weight_grams), 0) AS grams FROM crossdock_shipments"
        " WHERE route_id = ? AND status IN ('loading', 'departed')",
        (shipment["route_id"],),
    )
    grams = int(weighed["grams"]) if weighed else 0
    if pieces > int(route["capacity_pieces"]):
        raise ConflictError(
            f"route {route['code']} vehicle carries {route['capacity_pieces']} pieces;"
            f" {pieces} are loaded across its shipments"
        )
    if grams > int(route["capacity_grams"]):
        raise ConflictError(
            f"route {route['code']} vehicle carries {route['capacity_grams']} grams;"
            f" {grams} are loaded across its shipments"
        )


@mutation
def advance_shipment(
    db: Database, actor: str, code: str, action: str, at: str, reason: str = ""
) -> Row:
    action = v.require_choice(action, ACTIONS, "action")
    shipment = crossdock.get_shipment(db, code)
    moment = sc.parse_moment(at, "at")
    detail: dict[str, object] = {
        "code": code,
        "action": action,
        "at": sc.format_moment(moment),
    }

    if action == "release":
        if shipment["status"] != "held":
            raise StateError(f"shipment {code} is {shipment['status']}, not held")
        target = str(shipment["held_from"])
        db.execute(
            "UPDATE crossdock_shipments SET status = ?, held_from = '',"
            " hold_reason = '' WHERE id = ?",
            (target, shipment["id"]),
        )
        detail["to"] = target
    else:
        target = _TARGET[action]
        check_transition(str(shipment["status"]), target, _TRANSITIONS, "cross-dock shipment", code)
        if action == "receive":
            lines = crossdock_sortation.list_lines(db, code)
            if not lines:
                raise ConflictError(f"shipment {code} has no lines; declare what is expected")
            lane = crossdock.get_lane(db, str(shipment["lane_code"]))
            on_lane = db.query_one(
                "SELECT COALESCE(SUM(pallets), 0) AS n FROM crossdock_shipments"
                " WHERE lane_id = ? AND status IN"
                " ('received', 'sorting', 'staged', 'loading', 'held')",
                (lane["id"],),
            )
            used = int(on_lane["n"]) if on_lane else 0
            if used + int(shipment["pallets"]) > int(lane["max_pallets"]):
                raise ConflictError(
                    f"lane {lane['code']} holds {lane['max_pallets']} pallets;"
                    f" {used} are on it and this adds {shipment['pallets']}"
                )
            if shipment["appointment_id"] is not None:
                appt = db.query_one(
                    "SELECT status FROM dock_appointments WHERE id = ?",
                    (shipment["appointment_id"],),
                )
                if appt is None or appt["status"] not in ("unloading", "completed"):
                    raise ConflictError("the inbound appointment is not unloading or completed")
            db.execute(
                "UPDATE crossdock_shipments SET status = 'received', received_at = ? WHERE id = ?",
                (sc.format_moment(moment), shipment["id"]),
            )
        elif action == "stage":
            short = [
                str(line["item_code"])
                for line in crossdock_sortation.list_lines(db, code)
                if int(line["quantity_sorted"]) + int(line["quantity_damaged"])
                != int(line["quantity_expected"])
            ]
            if short:
                raise ConflictError(
                    f"shipment {code} cannot stage; unaccounted lines: {', '.join(short)}"
                )
            db.execute(
                "UPDATE crossdock_shipments SET status = 'staged', staged_at = ? WHERE id = ?",
                (sc.format_moment(moment), shipment["id"]),
            )
        elif action == "depart":
            unloaded = [
                str(line["item_code"])
                for line in crossdock_sortation.list_lines(db, code)
                if int(line["quantity_loaded"]) != int(line["quantity_sorted"])
            ]
            if unloaded:
                raise ConflictError(
                    f"shipment {code} cannot depart; unloaded lines: {', '.join(unloaded)}"
                )
            loaded_at = sc.parse_moment(str(shipment["loaded_at"]), "loaded at")
            if moment < loaded_at:
                raise ConflictError("departure cannot precede loading")
            _check_route_capacity(db, shipment)
            received = sc.parse_moment(str(shipment["received_at"]), "received at")
            dwell = sc.minutes_between(received, moment)
            lane = crossdock.get_lane(db, str(shipment["lane_code"]))
            breach = 1 if dwell > int(lane["target_dwell_minutes"]) else 0
            detail["dwell_minutes"] = dwell
            detail["dwell_breach"] = bool(breach)
            db.execute(
                "UPDATE crossdock_shipments SET status = 'departed', departed_at = ?,"
                " dwell_minutes = ?, dwell_breach = ? WHERE id = ?",
                (sc.format_moment(moment), dwell, breach, shipment["id"]),
            )
        elif action == "hold":
            cleaned = v.require_text(reason, "reason")
            detail["reason"] = cleaned
            db.execute(
                "UPDATE crossdock_shipments SET status = 'held', held_from = ?,"
                " hold_reason = ? WHERE id = ?",
                (shipment["status"], cleaned, shipment["id"]),
            )
        else:  # cancel
            cleaned = v.require_text(reason, "reason")
            if int(shipment["pieces_sorted"]) > 0:
                raise ConflictError(f"shipment {code} has sorted pieces; it cannot cancel")
            detail["reason"] = cleaned
            db.execute(
                "UPDATE crossdock_shipments SET status = 'cancelled', hold_reason = ? WHERE id = ?",
                (cleaned, shipment["id"]),
            )
    db.audit(
        actor,
        f"crossdock_shipment.{action}",
        "crossdock_shipment",
        int(shipment["id"]),
        detail,
    )
    return crossdock.get_shipment(db, code)
