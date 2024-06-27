"""Restaurant linen programmes: per-site table/kitchen/bar sets.

A programme is one restaurant site's daily-service linen set: how
many covers a day, on which weekdays, over how many par days, and
which items at how many milli-pieces per cover. Par is derived,
never typed: covers x pieces-per-cover x par days x buffer, ceiling
rounded (see :func:`foodbev_common.par_pieces`). This complements
hospitality banqueting -- events are one-off orders; a programme is
the standing daily service a contract then delivers against. The
optional contract link is checked to belong to the same customer
and site, so a programme cannot quietly bill another restaurant.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.contracts import get_contract
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.foodbev_common import (
    PROGRAMME_SELECT,
    active_item,
    active_site,
    ceil_div,
    fetch_programme,
    par_pieces,
    require_bps,
    require_count,
)
from linenloop.records import (
    check_transition,
    ensure_new_code,
    list_by_status,
    record_status_change,
)

SERVICE_STYLES = ("fine_dining", "casual", "cafe", "pub", "fast_casual", "canteen")
LINE_ROLES = ("table", "kitchen", "bar", "service")
PROGRAMME_STATUSES = ("draft", "active", "paused", "ended")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "ended"),
    "active": ("paused", "ended"),
    "paused": ("active", "ended"),
    "ended": (),
}
# Category guard per role: kitchen cloths are not tablecloths, and a
# uniform on a table line is a picking error waiting to happen.
_ROLE_CATEGORIES: dict[str, tuple[str, ...]] = {
    "table": ("tablecloth", "napkin", "other"),
    "kitchen": ("towel", "uniform", "other"),
    "bar": ("towel", "napkin", "other"),
    "service": ("uniform", "napkin", "other"),
}


def programme_lines(db: Database, programme_id: int) -> list[Row]:
    rows = db.query(
        "SELECT l.*, i.code AS item_code, i.name AS item_name, i.category,"
        " i.rental_cents, i.replacement_cents, i.wash_program"
        " FROM fb_programme_lines l JOIN items i ON i.id = l.item_id"
        " WHERE l.programme_id = ? ORDER BY l.role, i.code",
        (programme_id,),
    )
    return rows


def _decorate(db: Database, row: Row) -> Row:
    lines = programme_lines(db, int(row["id"]))
    for line in lines:
        line["daily_pieces"] = ceil_div(
            int(row["covers_per_day"]) * int(line["pieces_per_cover_milli"]), 1000
        )
        line["par_pieces"] = par_pieces(
            int(row["covers_per_day"]),
            int(line["pieces_per_cover_milli"]),
            int(row["par_days"]),
            int(line["buffer_bps"]),
        )
        line["daily_cost_cents"] = line["par_pieces"] * int(line["rental_cents"])
        line["effective_wash_program"] = line["wash_program_override"] or line["wash_program"]
    row["lines"] = lines
    row["par_total_pieces"] = sum(int(line["par_pieces"]) for line in lines)
    row["daily_cost_cents"] = sum(int(line["daily_cost_cents"]) for line in lines)
    return row


@mutation
def add_programme(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    site_code: str,
    name: str,
    service_style: str,
    covers_per_day: int,
    par_days: int,
    service_weekdays: str,
    starts_on: str,
    contract_code: str | None = None,
    ends_on: str | None = None,
) -> Row:
    """Open a draft programme. Covers, par days and weekdays are
    explicit: a par derived from unstated covers is a guess with a
    delivery note attached."""
    code = v.require_code(code)
    customer_site = active_site(db, customer_code, site_code)
    covers = require_count(covers_per_day, "covers per day", 1, 100000)
    days = require_count(par_days, "par days", 1, 31)
    weekdays = v.format_weekdays(v.parse_weekdays(service_weekdays, "service weekdays"))
    start = v.parse_date(starts_on, "start date")
    end = v.parse_date(ends_on, "end date") if ends_on else None
    if end is not None and end < start:
        raise ValidationError("end date must not be before start date")
    contract_id: int | None = None
    if contract_code:
        contract = get_contract(db, contract_code)
        if int(contract["customer_id"]) != int(customer_site["customer_id"]):
            raise StateError(f"contract {contract_code} belongs to {contract['customer_code']}")
        if contract["site_id"] is not None and int(contract["site_id"]) != int(customer_site["id"]):
            raise StateError(f"contract {contract_code} serves site {contract['site_code']}")
        if contract["status"] == "ended":
            raise StateError(f"contract {contract_code} has ended")
        contract_id = int(contract["id"])
    ensure_new_code(db, "fb_programmes", code, "programme")
    cursor = db.execute(
        "INSERT INTO fb_programmes (code, customer_id, site_id, contract_id, name,"
        " service_style, covers_per_day, par_days, service_weekdays, starts_on,"
        " ends_on, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            customer_site["customer_id"],
            customer_site["id"],
            contract_id,
            v.require_text(name, "name"),
            v.require_choice(service_style, SERVICE_STYLES, "service style"),
            covers,
            days,
            weekdays,
            start.isoformat(),
            end.isoformat() if end else None,
            actor,
            utc_now(),
        ),
    )
    db.audit(actor, "fb_programme.add", "fb_programme", int(cursor.lastrowid or 0), {"code": code})
    return get_programme(db, code)


def get_programme(db: Database, code: str) -> Row:
    return _decorate(db, fetch_programme(db, code))


def list_programmes(
    db: Database, status: str | None = None, customer_code: str | None = None, limit: int = 500
) -> list[Row]:
    rows = list_by_status(db, PROGRAMME_SELECT, "p", PROGRAMME_STATUSES, status, limit)
    if customer_code is not None:
        rows = [row for row in rows if row["customer_code"] == customer_code]
    return [_decorate(db, row) for row in rows]


@mutation
def set_programme_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, PROGRAMME_STATUSES, "status")
    row = fetch_programme(db, code)
    check_transition(str(row["status"]), status, _TRANSITIONS, "programme", code)
    if status == "active":
        lines = programme_lines(db, int(row["id"]))
        if not lines:
            raise ConflictError(f"programme {code} has no lines; add a set before activating")
        if not any(line["role"] == "table" for line in lines):
            raise ConflictError(f"programme {code} has no table line; daily service needs one")
    if status == "ended":
        open_days = db.query_one(
            "SELECT COUNT(*) AS n FROM fb_service_days WHERE programme_id = ? AND status = 'open'",
            (row["id"],),
        )
        if open_days and int(open_days["n"]) > 0:
            raise ConflictError(f"programme {code} has open service day(s); close them first")
    record_status_change(db, actor, "fb_programmes", "fb_programme", code, row, status)
    return get_programme(db, code)


@mutation
def set_programme_line(
    db: Database,
    actor: str,
    code: str,
    item_code: str,
    role: str,
    pieces_per_cover_milli: int,
    buffer_bps: int,
) -> Row:
    """Add or restate one set line (draft/paused programmes only:
    changing par under a running service day rewrites its variance)."""
    role = v.require_choice(role, LINE_ROLES, "line role")
    milli = require_count(pieces_per_cover_milli, "pieces per cover (milli)", 1, 100000)
    buffer = require_bps(buffer_bps, "buffer basis points", 10000)
    row = fetch_programme(db, code)
    if row["status"] not in ("draft", "paused"):
        raise StateError(f"programme {code} is {row['status']}; pause it before changing lines")
    item = active_item(db, item_code, _ROLE_CATEGORIES[role])
    existing = db.query_one(
        "SELECT id FROM fb_programme_lines WHERE programme_id = ? AND item_id = ? AND role = ?",
        (row["id"], item["id"], role),
    )
    if existing:
        db.execute(
            "UPDATE fb_programme_lines SET pieces_per_cover_milli = ?, buffer_bps = ? WHERE id = ?",
            (milli, buffer, existing["id"]),
        )
        line_id = int(existing["id"])
    else:
        cursor = db.execute(
            "INSERT INTO fb_programme_lines (programme_id, item_id, role,"
            " pieces_per_cover_milli, buffer_bps) VALUES (?, ?, ?, ?, ?)",
            (row["id"], item["id"], role, milli, buffer),
        )
        line_id = int(cursor.lastrowid or 0)
    db.audit(
        actor,
        "fb_programme.line",
        "fb_programme",
        int(row["id"]),
        {"code": code, "item": item_code, "role": role, "line_id": line_id},
    )
    return get_programme(db, code)


@mutation
def remove_programme_line(db: Database, actor: str, code: str, item_code: str, role: str) -> Row:
    role = v.require_choice(role, LINE_ROLES, "line role")
    row = fetch_programme(db, code)
    if row["status"] not in ("draft", "paused"):
        raise StateError(f"programme {code} is {row['status']}; pause it before changing lines")
    item = active_item(db, item_code)
    cursor = db.execute(
        "DELETE FROM fb_programme_lines WHERE programme_id = ? AND item_id = ? AND role = ?",
        (row["id"], item["id"], role),
    )
    if cursor.rowcount == 0:
        raise ConflictError(f"programme {code} has no {role} line for {item_code}")
    db.audit(
        actor,
        "fb_programme.line_remove",
        "fb_programme",
        int(row["id"]),
        {"code": code, "item": item_code, "role": role},
    )
    return get_programme(db, code)


@mutation
def set_covers(db: Database, actor: str, code: str, covers_per_day: int, reason: str) -> Row:
    """Restate expected covers (menu/season change); par follows."""
    covers = require_count(covers_per_day, "covers per day", 1, 100000)
    row = fetch_programme(db, code)
    if row["status"] == "ended":
        raise StateError(f"programme {code} has ended")
    if covers == int(row["covers_per_day"]):
        raise ConflictError(f"programme {code} already expects {covers} covers a day")
    db.execute("UPDATE fb_programmes SET covers_per_day = ? WHERE id = ?", (covers, row["id"]))
    db.audit(
        actor,
        "fb_programme.covers",
        "fb_programme",
        int(row["id"]),
        {
            "code": code,
            "from": int(row["covers_per_day"]),
            "to": covers,
            "reason": v.require_text(reason, "reason"),
        },
    )
    return get_programme(db, code)


def par_report(db: Database, code: str) -> dict[str, object]:
    """Par by role with the daily cost the billing run will use."""
    programme = get_programme(db, code)
    by_role: dict[str, int] = {}
    for line in programme["lines"]:
        by_role[str(line["role"])] = by_role.get(str(line["role"]), 0) + int(line["par_pieces"])
    return {
        "code": code,
        "status": programme["status"],
        "covers_per_day": programme["covers_per_day"],
        "par_days": programme["par_days"],
        "par_by_role": dict(sorted(by_role.items())),
        "par_total_pieces": programme["par_total_pieces"],
        "daily_cost_cents": programme["daily_cost_cents"],
        "lines": programme["lines"],
    }
