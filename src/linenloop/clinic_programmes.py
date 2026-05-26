"""Clinic programmes and stock pars.

A programme is the priced linen service a site runs -- chair linen
per dental chair, sterile packs for minor operations, a uniform
programme, vehicle stock, hospital blanket exchange, home packs --
with a per-piece price, an exchange fee, a decontamination fee per
flagged piece and a period minimum, all integer cents. The
programme kind must belong to the site kind: an ambulance station
has no chair linen to sell. Par lines state what each unit should
hold of each item (and the floor below which it is short); pars
across programmes may not promise a unit more pieces than it can
physically hold. A programme activates only once it has pars, and
ending one refuses while quarantine is still open against it.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.clinic_common import (
    CHILD_TABLES,
    ITEMS_BY_PROGRAMME,
    PROGRAMME_KINDS_BY_SITE,
    require_cents,
    require_count,
    stamp,
)
from linenloop.clinic_sites import get_site, get_unit, require_active_site
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    upsert_child,
)

PROGRAMME_STATUSES = ("draft", "active", "paused", "ended")
_PROGRAMME_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "ended"),
    "active": ("paused", "ended"),
    "paused": ("active", "ended"),
    "ended": (),
}
_PROGRAMME_SELECT = (
    "SELECT x.*, s.code AS site_code, s.site_kind AS site_kind"
    " FROM clinic_programmes x JOIN clinic_sites s ON s.id = x.site_id"
)
_PAR_SELECT = (
    "SELECT x.id, p.code AS programme_code, u.code AS unit_code,"
    " x.item_kind, x.par_qty, x.min_qty"
    " FROM clinic_par_lines x"
    " JOIN clinic_programmes p ON p.id = x.programme_id"
    " JOIN clinic_units u ON u.id = x.unit_id"
)


@mutation
def add_programme(
    db: Database,
    actor: str,
    code: str,
    site_code: str,
    programme_kind: str,
    name: str,
    starts_on: str,
    per_piece_cents: int,
    ends_on: str = "",
    exchange_fee_cents: int = 0,
    decon_fee_cents: int = 0,
    minimum_cents: int = 0,
) -> Row:
    code = v.require_code(code, "programme code")
    site = require_active_site(db, site_code)
    kind = v.require_choice(
        programme_kind, PROGRAMME_KINDS_BY_SITE[str(site["site_kind"])], "programme kind"
    )
    start = v.parse_date(starts_on, "programme start")
    end = v.parse_date(ends_on, "programme end") if ends_on.strip() else None
    if end is not None and end < start:
        raise ConflictError("programme end must not be before its start")
    create_coded(
        db,
        actor,
        "clinic_programmes",
        "clinic_programme",
        "clinic programme",
        {
            "code": code,
            "site_id": site["id"],
            "programme_kind": kind,
            "name": v.require_text(name, "programme name"),
            "starts_on": start.isoformat(),
            "ends_on": end.isoformat() if end else "",
            "per_piece_cents": require_cents(per_piece_cents, "per-piece price", 1),
            "exchange_fee_cents": require_cents(exchange_fee_cents, "exchange fee"),
            "decon_fee_cents": require_cents(decon_fee_cents, "decon fee"),
            "minimum_cents": require_cents(minimum_cents, "period minimum"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_programme(db, code)


def get_programme(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _PROGRAMME_SELECT, code, "clinic programme")


def programme_detail(db: Database, code: str) -> Row:
    """One programme with its par lines and lifetime exchange totals."""
    programme = get_programme(db, code)
    programme["par_lines"] = list_pars(db, code, None, 10000)
    totals = db.query_one(
        "SELECT COUNT(*) AS exchanges,"
        " COALESCE(SUM(delivered_qty), 0) AS delivered_qty,"
        " COALESCE(SUM(collected_qty), 0) AS collected_qty,"
        " COALESCE(SUM(flagged_qty), 0) AS flagged_qty"
        " FROM clinic_exchanges WHERE programme_id = ?",
        (programme["id"],),
    )
    programme["exchange_totals"] = totals or {}
    return programme


def list_programmes(
    db: Database, site_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, PROGRAMME_STATUSES)
    site = v.require_code(site_code, "site code") if site_code else None
    return list_select(
        db, _PROGRAMME_SELECT, "x.code", limit, ("s.code", site), ("x.status", cleaned)
    )


@mutation
def set_programme_status(db: Database, actor: str, code: str, status: str) -> Row:
    programme = get_programme(db, code)
    target = status.strip().lower()
    if target == "active":
        pars = db.query_one(
            "SELECT COUNT(*) AS n FROM clinic_par_lines WHERE programme_id = ?",
            (programme["id"],),
        )
        if not pars or int(pars["n"]) == 0:
            raise StateError(f"clinic programme {code} has no par lines; set pars first")
        site = get_site(db, str(programme["site_code"]))
        if site["status"] != "active":
            raise StateError(f"clinic site {site['code']} is {site['status']}, not active")
    if target == "ended":
        open_cases = db.query_one(
            "SELECT COUNT(*) AS n FROM clinic_quarantines"
            " WHERE programme_id = ? AND status IN ('quarantined', 'decon')",
            (programme["id"],),
        )
        if open_cases and int(open_cases["n"]) > 0:
            raise StateError(
                f"clinic programme {code} still has {open_cases['n']} open"
                " quarantine case(s); clear them first"
            )
    move_status(
        db,
        actor,
        "clinic_programmes",
        "clinic_programme",
        "clinic programme",
        programme,
        status,
        _PROGRAMME_TRANSITIONS,
    )
    return get_programme(db, code)


def require_active_programme(db: Database, code: str) -> Row:
    """The programme new work may attach to, or a loud refusal."""
    programme = get_programme(db, code)
    if programme["status"] != "active":
        raise StateError(
            f"clinic programme {code} is {programme['status']}; only an active programme takes work"
        )
    return programme


@mutation
def set_par(
    db: Database,
    actor: str,
    programme_code: str,
    unit_code: str,
    item_kind: str,
    par_qty: int,
    min_qty: int = 0,
) -> Row:
    programme = get_programme(db, programme_code)
    if programme["status"] == "ended":
        raise StateError(f"clinic programme {programme_code} has ended; its pars are frozen")
    unit = get_unit(db, unit_code)
    if unit["site_id"] != programme["site_id"]:
        raise ConflictError(
            f"unit {unit_code} belongs to site {unit['site_code']}, not {programme['site_code']}"
        )
    if unit["status"] == "retired":
        raise StateError(f"clinic unit {unit_code} is retired; it holds no par")
    item = v.require_choice(
        item_kind, ITEMS_BY_PROGRAMME[str(programme["programme_kind"])], "item kind"
    )
    par = require_count(par_qty, "par quantity", 1, 100000)
    floor = require_count(min_qty, "minimum quantity", 0, 100000)
    if floor > par:
        raise ConflictError(f"minimum quantity {floor} cannot exceed par quantity {par}")
    promised = db.query_one(
        "SELECT COALESCE(SUM(par_qty), 0) AS total FROM clinic_par_lines"
        " WHERE unit_id = ? AND NOT (programme_id = ? AND item_kind = ?)",
        (unit["id"], programme["id"], item),
    )
    others = int(promised["total"]) if promised else 0
    if others + par > int(unit["capacity_pieces"]):
        raise ConflictError(
            f"pars would promise unit {unit_code} {others + par} pieces"
            f" over its capacity of {unit['capacity_pieces']}"
        )
    upsert_child(
        db,
        "clinic_par_lines",
        {"programme_id": programme["id"], "unit_id": unit["id"], "item_kind": item},
        {"par_qty": par, "min_qty": floor},
        CHILD_TABLES,
    )
    audit_row(
        db,
        actor,
        "clinic_programme.par_set",
        "clinic_programme",
        int(programme["id"]),
        {"code": programme_code, "unit": unit_code, "item": item, "par": par, "min": floor},
    )
    rows = list_pars(db, programme_code, unit_code, 10000)
    return next(row for row in rows if row["item_kind"] == item)


def list_pars(
    db: Database,
    programme_code: str | None = None,
    unit_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    programme = v.require_code(programme_code, "programme code") if programme_code else None
    unit = v.require_code(unit_code, "unit code") if unit_code else None
    return list_select(
        db,
        _PAR_SELECT,
        "programme_code, unit_code, x.item_kind",
        limit,
        ("p.code", programme),
        ("u.code", unit),
    )


def par_shortfalls(db: Database, site_code: str | None = None, limit: int = 500) -> list[Row]:
    """Par lines whose outstanding stock sits below the floor.

    Outstanding is the exchange ledger's exact net (delivered minus
    collected) per programme, unit and item; a unit that has never
    been stocked nets zero and is short by its whole floor.
    """
    v.require_int(limit, "limit", 1, 10000)
    site = v.require_code(site_code, "site code") if site_code else None
    return db.query(
        "SELECT s.code AS site_code, p.code AS programme_code, u.code AS unit_code,"
        " par.item_kind, par.par_qty, par.min_qty,"
        " COALESCE(net.qty, 0) AS outstanding_qty,"
        " par.min_qty - COALESCE(net.qty, 0) AS deficit_qty"
        " FROM clinic_par_lines par"
        " JOIN clinic_programmes p ON p.id = par.programme_id"
        " JOIN clinic_sites s ON s.id = p.site_id"
        " JOIN clinic_units u ON u.id = par.unit_id"
        " LEFT JOIN ("
        "   SELECT e.programme_id, e.unit_id, l.item_kind,"
        "          SUM(l.delivered_qty - l.collected_qty) AS qty"
        "   FROM clinic_exchange_lines l"
        "   JOIN clinic_exchanges e ON e.id = l.exchange_id"
        "   GROUP BY e.programme_id, e.unit_id, l.item_kind"
        " ) net ON net.programme_id = par.programme_id"
        "      AND net.unit_id = par.unit_id AND net.item_kind = par.item_kind"
        " WHERE p.status = 'active' AND u.status = 'active'"
        "   AND (? IS NULL OR s.code = ?)"
        "   AND COALESCE(net.qty, 0) < par.min_qty"
        " ORDER BY s.code, p.code, u.code, par.item_kind LIMIT ?",
        (site, site, limit),
    )
