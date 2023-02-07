"""Territories: named groups of customer sites served as one round.

A site belongs to at most one territory. That exclusivity is the point:
territory workload, carrier rates scoped to a territory and driver
familiarity all assume a site has one home round, so reassigning means
unassigning first and the move is visible in the audit trail rather
than a silent overwrite. Territories may name a home plant; sites are
not forced to match it, because a territory straddling two plants
during a transition is a real operating shape.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError
from linenloop.plants import get_plant
from linenloop.records import check_transition, ensure_new_code, fetch_by_code, list_coded
from linenloop.sites import get_site, require_active_site

TERRITORY_STATUSES = ("active", "paused", "retired")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("paused", "retired"),
    "paused": ("active", "retired"),
    "retired": (),
}
# The coverage window: four whole weeks, so weekday patterns in
# delivery schedules cancel out instead of skewing the comparison.
COVERAGE_DAYS = 28


@mutation
def add_territory(
    db: Database, actor: str, code: str, name: str, plant_code: str | None = None
) -> Row:
    code = v.require_code(code, "territory code")
    ensure_new_code(db, "territories", code, "territory")
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else None
    cursor = db.execute(
        "INSERT INTO territories (code, name, plant_id, created_at) VALUES (?, ?, ?, ?)",
        (code, v.require_text(name, "name"), plant_id, utc_now()),
    )
    territory_id = int(cursor.lastrowid or 0)
    db.audit(actor, "territory.add", "territory", territory_id, {"code": code})
    return get_territory(db, code)


def get_territory(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        "SELECT t.*, p.code AS plant_code,"
        " (SELECT COUNT(*) FROM territory_sites ts WHERE ts.territory_id = t.id) AS sites"
        " FROM territories t LEFT JOIN plants p ON p.id = t.plant_id WHERE t.code = ?",
        code,
        "territory",
        "territory code",
    )


def list_territories(
    db: Database, status: str | None = None, plant_code: str | None = None, limit: int = 500
) -> list[Row]:
    status = v.check_listing(limit, status, TERRITORY_STATUSES)
    rows = list_coded(db, "territories", limit, ("status", status))
    # Plant filtering and site counts are joined in Python: list_coded
    # owns the coded-table shape, and territory counts are small.
    result: list[Row] = []
    for row in rows:
        territory = get_territory(db, str(row["code"]))
        if plant_code is not None and territory["plant_code"] != plant_code:
            continue
        result.append(territory)
    return result


@mutation
def set_territory_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, TERRITORY_STATUSES, "status")
    territory = get_territory(db, code)
    check_transition(str(territory["status"]), status, _TRANSITIONS, "territory", code)
    if status == "retired" and int(territory["sites"]) > 0:
        raise ConflictError(
            f"territory {code} still holds {territory['sites']} site(s);"
            " unassign them before retiring it"
        )
    db.execute("UPDATE territories SET status = ? WHERE id = ?", (status, territory["id"]))
    db.audit(
        actor,
        "territory.status",
        "territory",
        int(territory["id"]),
        {"code": code, "from": territory["status"], "to": status},
    )
    return get_territory(db, code)


def _assignment(db: Database, site_id: int) -> Row | None:
    return db.query_one(
        "SELECT ts.territory_id, ts.site_id, ts.assigned_at, t.code AS territory_code,"
        " s.code AS site_code, cu.code AS customer_code"
        " FROM territory_sites ts JOIN territories t ON t.id = ts.territory_id"
        " JOIN customer_sites s ON s.id = ts.site_id"
        " JOIN customers cu ON cu.id = s.customer_id WHERE ts.site_id = ?",
        (site_id,),
    )


@mutation
def assign_site(
    db: Database, actor: str, territory_code: str, customer_code: str, site_code: str
) -> Row:
    territory = get_territory(db, territory_code)
    if territory["status"] != "active":
        raise StateError(f"territory {territory_code} is {territory['status']}")
    site = require_active_site(db, customer_code, site_code)
    existing = _assignment(db, int(site["id"]))
    if existing is not None:
        raise ConflictError(
            f"site {customer_code}/{site_code} is already in territory"
            f" {existing['territory_code']}; unassign it first"
        )
    db.execute(
        "INSERT INTO territory_sites (territory_id, site_id, assigned_at) VALUES (?, ?, ?)",
        (territory["id"], site["id"], utc_now()),
    )
    db.audit(
        actor,
        "territory.assign",
        "territory",
        int(territory["id"]),
        {"territory": territory_code, "customer": customer_code, "site": site_code},
    )
    assigned = _assignment(db, int(site["id"]))
    if assigned is None:  # pragma: no cover - the insert above just wrote it
        raise NotFoundError(f"no such site: {customer_code}/{site_code}")
    return assigned


@mutation
def unassign_site(
    db: Database, actor: str, territory_code: str, customer_code: str, site_code: str
) -> Row:
    territory = get_territory(db, territory_code)
    site = get_site(db, customer_code, site_code)
    existing = _assignment(db, int(site["id"]))
    if existing is None or int(existing["territory_id"]) != int(territory["id"]):
        raise NotFoundError(
            f"site {customer_code}/{site_code} is not in territory {territory_code}"
        )
    db.execute("DELETE FROM territory_sites WHERE site_id = ?", (site["id"],))
    db.audit(
        actor,
        "territory.unassign",
        "territory",
        int(territory["id"]),
        {"territory": territory_code, "customer": customer_code, "site": site_code},
    )
    return {
        "territory_code": territory_code,
        "customer_code": customer_code,
        "site_code": site_code,
        "assigned": False,
    }


def list_territory_sites(db: Database, territory_code: str) -> list[Row]:
    territory = get_territory(db, territory_code)
    return db.query(
        "SELECT cu.code AS customer_code, s.code AS site_code, s.name AS site_name,"
        " s.status, s.latitude, s.longitude, ts.assigned_at"
        " FROM territory_sites ts JOIN customer_sites s ON s.id = ts.site_id"
        " JOIN customers cu ON cu.id = s.customer_id"
        " WHERE ts.territory_id = ? ORDER BY cu.code, s.code",
        (territory["id"],),
    )


def site_territory(db: Database, customer_code: str, site_code: str) -> Row | None:
    """The territory holding one site, or None when unassigned."""
    site = get_site(db, customer_code, site_code)
    return _assignment(db, int(site["id"]))


def unassigned_sites(db: Database, limit: int = 500) -> list[Row]:
    """Active sites in no territory: the coverage gap, named."""
    v.require_int(limit, "limit", 1, 10000)
    return db.query(
        "SELECT cu.code AS customer_code, s.code AS site_code, s.name AS site_name,"
        " s.latitude, s.longitude FROM customer_sites s"
        " JOIN customers cu ON cu.id = s.customer_id"
        " LEFT JOIN territory_sites ts ON ts.site_id = s.id"
        " WHERE ts.site_id IS NULL AND s.status = 'active'"
        " ORDER BY cu.code, s.code LIMIT ?",
        (limit,),
    )


def _window(as_of: str) -> tuple[str, str]:
    end = v.parse_date(as_of, "as-of date")
    start = end - timedelta(days=COVERAGE_DAYS - 1)
    return start.isoformat(), end.isoformat()


def coverage_report(db: Database, as_of: str) -> dict[str, Any]:
    """Sites, customers and recent deliveries per territory.

    Deliveries are counted through the contract's site, in the last
    28 days inclusive of ``as_of``, excluding cancelled work. A
    delivery on a contract with no site belongs to no territory and is
    not invented into one; unassigned sites are listed by name.
    """
    start, end = _window(as_of)
    rows = db.query(
        "SELECT t.code AS territory_code, t.name, t.status, p.code AS plant_code,"
        " COUNT(DISTINCT ts.site_id) AS sites,"
        " COUNT(DISTINCT s.customer_id) AS customers,"
        " COUNT(DISTINCT d.id) AS deliveries,"
        " COALESCE(SUM(dl.quantity_planned), 0) AS planned_pieces"
        " FROM territories t LEFT JOIN plants p ON p.id = t.plant_id"
        " LEFT JOIN territory_sites ts ON ts.territory_id = t.id"
        " LEFT JOIN customer_sites s ON s.id = ts.site_id"
        " LEFT JOIN contracts c ON c.site_id = ts.site_id"
        " LEFT JOIN deliveries d ON d.contract_id = c.id"
        "   AND d.scheduled_on BETWEEN ? AND ? AND d.status <> 'cancelled'"
        " LEFT JOIN delivery_lines dl ON dl.delivery_id = d.id"
        " GROUP BY t.id ORDER BY t.code",
        (start, end),
    )
    unassigned = unassigned_sites(db)
    return {
        "as_of": end,
        "window_start": start,
        "window_end": end,
        "window_days": COVERAGE_DAYS,
        "territories": rows,
        "unassigned_sites": unassigned,
        "unassigned_site_count": len(unassigned),
    }


def workload_balance(db: Database, as_of: str) -> dict[str, Any]:
    """Delivery workload per territory against the mean.

    ``imbalance_bps`` is the spread between busiest and quietest
    territory as basis points of the mean, so 10000 bps means the
    spread equals one whole average territory. Paused and retired
    territories are excluded: balance is a question about the rounds
    actually running. With no deliveries the imbalance is 0, not a
    division by an empty mean.
    """
    report = coverage_report(db, as_of)
    active = [row for row in report["territories"] if row["status"] == "active"]
    total = sum(int(row["deliveries"]) for row in active)
    count = len(active)
    mean_milli = total * 1000 // count if count else 0
    rows: list[dict[str, Any]] = []
    for row in active:
        deliveries = int(row["deliveries"])
        rows.append(
            {
                "territory_code": row["territory_code"],
                "sites": int(row["sites"]),
                "customers": int(row["customers"]),
                "deliveries": deliveries,
                "share_bps": deliveries * 10000 // total if total else 0,
                "deviation_bps": ((deliveries * count - total) * 10000 // total if total else 0),
            }
        )
    counts = [int(row["deliveries"]) for row in active]
    imbalance = (max(counts) - min(counts)) * count * 10000 // total if counts and total else 0
    return {
        "as_of": report["as_of"],
        "window_start": report["window_start"],
        "window_end": report["window_end"],
        "territories": rows,
        "total_deliveries": total,
        "mean_deliveries_milli": mean_milli,
        "imbalance_bps": imbalance,
        "unassigned_site_count": report["unassigned_site_count"],
    }
