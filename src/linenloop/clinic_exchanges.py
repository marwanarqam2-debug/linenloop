"""The exchange ledger: deliveries, collections, flagged returns.

Every movement of clinic linen is one exchange with item lines:
delivered, collected, and the infection-flagged subset of the
collection. Header totals are the line sums and the variance is
delivered minus collected, so the ledger reconciles exactly --
outstanding stock per programme, unit and item is the running net,
and a collection that would drive any item negative refuses,
because you cannot collect linen the unit was never given. A
hospital blanket exchange and a care visit exchange must carry
the synthetic reference of the transport or visit they serviced.
Flagged pieces open a quarantine case in the same transaction.
Reconciling an exchange whose variance is non-zero or which
carried flagged pieces is a second-person act: that is the moment
a shortage or a decon charge becomes billable fact.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.clinic_common import (
    EXCHANGE_KINDS,
    ITEMS_BY_PROGRAMME,
    insert_child_row,
    optional_synthetic_code,
    parse_exchange_lines,
    parse_moment_text,
    stamp,
    synthetic_code,
)
from linenloop.clinic_programmes import require_active_programme
from linenloop.clinic_quarantine import create_for_exchange
from linenloop.clinic_sites import get_site, get_unit
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.records import (
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    require_second_person,
)

EXCHANGE_STATUSES = ("recorded", "disputed", "reconciled")
_EXCHANGE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("disputed", "reconciled"),
    "disputed": ("reconciled",),
    "reconciled": (),
}
_EXCHANGE_SELECT = (
    "SELECT x.*, p.code AS programme_code, p.programme_kind AS programme_kind,"
    " u.code AS unit_code, s.code AS site_code"
    " FROM clinic_exchanges x"
    " JOIN clinic_programmes p ON p.id = x.programme_id"
    " JOIN clinic_units u ON u.id = x.unit_id"
    " JOIN clinic_sites s ON s.id = p.site_id"
)
_REFERENCE_KINDS = {"hospital_exchange": "blanket_exchange", "visit_exchange": "home_packs"}


@mutation
def record_exchange(
    db: Database,
    actor: str,
    code: str,
    programme_code: str,
    unit_code: str,
    exchange_kind: str,
    occurred_at: str,
    lines: str,
    reference_code: str = "",
) -> Row:
    code = v.require_code(code, "exchange code")
    programme = require_active_programme(db, programme_code)
    unit = get_unit(db, unit_code)
    if unit["site_id"] != programme["site_id"]:
        raise ConflictError(
            f"unit {unit_code} belongs to site {unit['site_code']}, not {programme['site_code']}"
        )
    if unit["status"] != "active":
        raise StateError(f"clinic unit {unit_code} is {unit['status']}; it takes no exchanges")
    kind = v.require_choice(exchange_kind, EXCHANGE_KINDS, "exchange kind")
    required_programme = _REFERENCE_KINDS.get(kind)
    if required_programme and programme["programme_kind"] != required_programme:
        raise ConflictError(
            f"a {kind} needs a {required_programme} programme, not {programme['programme_kind']}"
        )
    if required_programme:
        reference = synthetic_code(reference_code, "exchange reference")
    else:
        reference = optional_synthetic_code(reference_code, "exchange reference")
    moment, moment_text = parse_moment_text(occurred_at, "exchange moment")
    if moment.date().isoformat() < str(programme["starts_on"]):
        raise ConflictError("an exchange cannot predate its programme start")
    parsed = parse_exchange_lines(lines)
    allowed_items = ITEMS_BY_PROGRAMME[str(programme["programme_kind"])]
    for item, _, _, _ in parsed:
        if item not in allowed_items:
            raise ConflictError(
                f"item {item} does not belong to a {programme['programme_kind']} programme"
            )
    _check_outstanding(db, programme, unit, parsed)
    delivered = sum(line[1] for line in parsed)
    collected = sum(line[2] for line in parsed)
    flagged = sum(line[3] for line in parsed)
    exchange_id = create_coded(
        db,
        actor,
        "clinic_exchanges",
        "clinic_exchange",
        "clinic exchange",
        {
            "code": code,
            "programme_id": programme["id"],
            "unit_id": unit["id"],
            "exchange_kind": kind,
            "occurred_at": moment_text,
            "reference_code": reference,
            "delivered_qty": delivered,
            "collected_qty": collected,
            "flagged_qty": flagged,
            "variance_qty": delivered - collected,
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "programme": programme_code, "unit": unit_code, "flagged": flagged},
    )
    for item, line_delivered, line_collected, line_flagged in parsed:
        insert_child_row(
            db,
            "clinic_exchange_lines",
            {
                "exchange_id": exchange_id,
                "item_kind": item,
                "delivered_qty": line_delivered,
                "collected_qty": line_collected,
                "flagged_qty": line_flagged,
            },
        )
    quarantine_code = ""
    if flagged > 0:
        site = get_site(db, str(programme["site_code"]))
        quarantine_code = create_for_exchange(
            db,
            actor,
            {"id": exchange_id, "code": code},
            int(programme["id"]),
            flagged,
            moment,
            int(site["decon_sla_hours"]),
        )
    result = get_exchange(db, code)
    result["quarantine_code"] = quarantine_code
    return result


def _check_outstanding(
    db: Database,
    programme: Row,
    unit: Row,
    parsed: list[tuple[str, int, int, int]],
) -> None:
    """Refuse collections beyond stock held, and over-capacity nets."""
    rows = db.query(
        "SELECT l.item_kind, SUM(l.delivered_qty - l.collected_qty) AS net"
        " FROM clinic_exchange_lines l"
        " JOIN clinic_exchanges e ON e.id = l.exchange_id"
        " WHERE e.programme_id = ? AND e.unit_id = ? GROUP BY l.item_kind",
        (programme["id"], unit["id"]),
    )
    net = {str(row["item_kind"]): int(row["net"]) for row in rows}
    for item, delivered, collected, _ in parsed:
        held = net.get(item, 0)
        if collected > held + delivered:
            raise ConflictError(
                f"collecting {collected} {item} from unit {unit['code']}"
                f" exceeds the {held + delivered} it holds"
            )
        net[item] = held + delivered - collected
    total_net = sum(net.values())
    if total_net > int(unit["capacity_pieces"]):
        raise ConflictError(
            f"exchange would leave unit {unit['code']} holding {total_net} pieces"
            f" over its capacity of {unit['capacity_pieces']}"
        )


def get_exchange(db: Database, code: str) -> Row:
    exchange = fetch_coded_row(db, _EXCHANGE_SELECT, code, "clinic exchange")
    exchange["lines"] = db.query(
        "SELECT item_kind, delivered_qty, collected_qty, flagged_qty"
        " FROM clinic_exchange_lines WHERE exchange_id = ? ORDER BY item_kind",
        (exchange["id"],),
    )
    return exchange


def list_exchanges(
    db: Database,
    programme_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, EXCHANGE_STATUSES)
    programme = v.require_code(programme_code, "programme code") if programme_code else None
    return list_select(
        db,
        _EXCHANGE_SELECT,
        "x.occurred_at, x.code",
        limit,
        ("p.code", programme),
        ("x.status", cleaned),
    )


@mutation
def reconcile_exchange(db: Database, actor: str, code: str, on: str) -> Row:
    exchange = get_exchange(db, code)
    day = v.parse_date(on, "reconciled date")
    if day.isoformat() < str(exchange["occurred_at"])[:10]:
        raise ConflictError("an exchange cannot reconcile before it occurred")
    if int(exchange["variance_qty"]) != 0 or int(exchange["flagged_qty"]) > 0:
        require_second_person(actor, str(exchange["created_by"]), "exchange reconciliation")
    move_status(
        db,
        actor,
        "clinic_exchanges",
        "clinic_exchange",
        "clinic exchange",
        exchange,
        "reconciled",
        _EXCHANGE_TRANSITIONS,
        extra={"reconciled_by": actor, "reconciled_on": day.isoformat()},
    )
    return get_exchange(db, code)


@mutation
def dispute_exchange(db: Database, actor: str, code: str, reason: str) -> Row:
    exchange = get_exchange(db, code)
    move_status(
        db,
        actor,
        "clinic_exchanges",
        "clinic_exchange",
        "clinic exchange",
        exchange,
        "disputed",
        _EXCHANGE_TRANSITIONS,
        extra={"dispute_reason": v.require_text(reason, "dispute reason", 500)},
    )
    return get_exchange(db, code)


def outstanding(
    db: Database,
    programme_code: str | None = None,
    unit_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    """Exact net stock held per programme, unit and item."""
    v.require_int(limit, "limit", 1, 10000)
    programme = v.require_code(programme_code, "programme code") if programme_code else None
    unit = v.require_code(unit_code, "unit code") if unit_code else None
    return db.query(
        "SELECT p.code AS programme_code, u.code AS unit_code, l.item_kind,"
        " SUM(l.delivered_qty) AS delivered_qty,"
        " SUM(l.collected_qty) AS collected_qty,"
        " SUM(l.flagged_qty) AS flagged_qty,"
        " SUM(l.delivered_qty - l.collected_qty) AS outstanding_qty"
        " FROM clinic_exchange_lines l"
        " JOIN clinic_exchanges e ON e.id = l.exchange_id"
        " JOIN clinic_programmes p ON p.id = e.programme_id"
        " JOIN clinic_units u ON u.id = e.unit_id"
        " WHERE (? IS NULL OR p.code = ?) AND (? IS NULL OR u.code = ?)"
        " GROUP BY p.code, u.code, l.item_kind"
        " HAVING SUM(l.delivered_qty - l.collected_qty) <> 0"
        " ORDER BY p.code, u.code, l.item_kind LIMIT ?",
        (programme, programme, unit, unit, limit),
    )
