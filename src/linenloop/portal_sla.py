"""SLA reporting packs: OTIF, shortages and credits per period.

A pack snapshots one customer's service in one period from records
the plant already keeps, on the same basis as the service-level
round: a delivery is on time when its audit-stamped completion
date is its scheduled date or earlier (where no completion stamp
exists the scheduled date is taken at face value and the line says
so by carrying no completion date), in full when every deliver
line's actual met its plan, and OTIF when both hold. Credits are
summarised from service credits whose period sits inside the pack
period -- proposed, approved and applied alike in the headline,
applied named separately, rejected excluded -- never recomputed
here, because the credit round owns that arithmetic.

Packs are draft until published; publishing freezes the pack for
the customer and is refused for an empty period, because publishing
"no deliveries" as an SLA result would read as perfect service.
``otif_bps`` is None when nothing completed: no data is not 100%.
The target, when a service level exists for the customer, is
snapshotted onto the pack so later target changes cannot rewrite
history.
"""

from __future__ import annotations

from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.portal_common import (
    audit,
    create_row,
    customer_row,
    fetch_coded,
    insert_child_row,
    list_rows,
    ratio_bps,
    resolve_site,
    stamp,
)
from linenloop.records import check_transition, record_status_change

PACK_STATUSES = ("draft", "published")
_TRANSITIONS: dict[str, tuple[str, ...]] = {"draft": ("published",), "published": ()}

_SELECT = (
    "SELECT x.*, cu.code AS customer_code, s.code AS site_code"
    " FROM portal_sla_packs x JOIN customers cu ON cu.id = x.customer_id"
    " LEFT JOIN customer_sites s ON s.id = x.site_id"
)


def _delivery_rows(
    db: Database, customer_id: int, site_id: int | None, start: str, end: str
) -> list[Row]:
    return db.query(
        "SELECT d.id, d.code, d.scheduled_on, COALESCE(s.code, '') AS site_code,"
        " (SELECT substr(a.created_at, 1, 10) FROM audit_log a"
        "   WHERE a.entity = 'delivery' AND a.entity_id = d.id"
        "     AND a.action = 'delivery.status'"
        '     AND a.detail LIKE \'%"to": "delivered"%\''
        "   ORDER BY a.id DESC LIMIT 1) AS completed_on,"
        " COALESCE((SELECT SUM(dl.quantity_planned) FROM delivery_lines dl"
        "   WHERE dl.delivery_id = d.id AND dl.kind = 'deliver'), 0) AS planned,"
        " COALESCE((SELECT SUM(COALESCE(dl.quantity_actual, 0))"
        "   FROM delivery_lines dl"
        "   WHERE dl.delivery_id = d.id AND dl.kind = 'deliver'), 0) AS delivered,"
        " COALESCE((SELECT COUNT(*) FROM delivery_lines dl"
        "   WHERE dl.delivery_id = d.id AND dl.kind = 'deliver'"
        "     AND COALESCE(dl.quantity_actual, 0) < dl.quantity_planned), 0)"
        "   AS short_lines"
        " FROM deliveries d JOIN contracts c ON c.id = d.contract_id"
        " LEFT JOIN customer_sites s ON s.id = c.site_id"
        " WHERE d.status = 'delivered' AND c.customer_id = ?"
        " AND d.scheduled_on BETWEEN ? AND ? AND (? IS NULL OR c.site_id = ?)"
        " ORDER BY d.scheduled_on, d.code",
        (customer_id, start, end, site_id, site_id),
    )


@mutation
def generate_pack(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    period_start: str,
    period_end: str,
    site_code: str = "",
) -> dict[str, object]:
    """Generate a draft SLA pack; one per customer, site scope, period."""
    start, end = v.parse_period(period_start, period_end)
    customer = customer_row(db, customer_code)
    site_id = int(resolve_site(db, customer_code, site_code)["id"]) if site_code else None
    existing = db.query_one(
        "SELECT code FROM portal_sla_packs WHERE customer_id = ? AND site_id IS ?"
        " AND period_start = ? AND period_end = ?",
        (customer["id"], site_id, start.isoformat(), end.isoformat()),
    )
    if existing:
        raise ConflictError(f"SLA pack {existing['code']} already covers this scope and period")
    rows = _delivery_rows(db, int(customer["id"]), site_id, start.isoformat(), end.isoformat())
    lines: list[dict[str, Any]] = []
    for row in rows:
        completed = str(row["completed_on"]) if row["completed_on"] else ""
        on_time = 1 if not completed or completed <= str(row["scheduled_on"]) else 0
        in_full = 1 if int(row["short_lines"]) == 0 else 0
        lines.append(
            {
                "delivery_id": int(row["id"]),
                "delivery_code": str(row["code"]),
                "site_code": str(row["site_code"]),
                "scheduled_on": str(row["scheduled_on"]),
                "completed_on": completed,
                "on_time": on_time,
                "in_full": in_full,
                "planned_pieces": int(row["planned"]),
                "delivered_pieces": int(row["delivered"]),
                "shortage_pieces": int(row["planned"]) - int(row["delivered"]),
                "short_lines": int(row["short_lines"]),
            }
        )
    deliveries = len(lines)
    on_time_count = sum(int(line["on_time"]) for line in lines)
    in_full_count = sum(int(line["in_full"]) for line in lines)
    otif_count = sum(int(line["on_time"]) * int(line["in_full"]) for line in lines)
    otif_bps = ratio_bps(otif_count, deliveries) if deliveries else None
    level = db.query_one(
        "SELECT otif_target_bps FROM service_levels WHERE customer_id = ?"
        " AND status = 'active' ORDER BY id LIMIT 1",
        (customer["id"],),
    )
    target_bps = int(level["otif_target_bps"]) if level else None
    meets = None
    if otif_bps is not None and target_bps is not None:
        meets = 1 if otif_bps >= target_bps else 0
    credits = db.query_one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(credit_cents), 0) AS total,"
        " COALESCE(SUM(CASE WHEN status = 'applied' THEN credit_cents ELSE 0 END), 0)"
        " AS applied FROM service_credits WHERE customer_id = ?"
        " AND status <> 'rejected' AND period_start >= ? AND period_end <= ?",
        (customer["id"], start.isoformat(), end.isoformat()),
    )
    pack_id = create_row(
        db,
        actor,
        "portal_sla_packs",
        "portal_sla_pack",
        "portal SLA pack",
        {
            "code": v.require_code(code, "SLA pack code"),
            "customer_id": int(customer["id"]),
            "site_id": site_id,
            "period_start": start.isoformat(),
            "period_end": end.isoformat(),
            "status": "draft",
            "deliveries": deliveries,
            "on_time": on_time_count,
            "in_full": in_full_count,
            "otif": otif_count,
            "otif_bps": otif_bps,
            "target_bps": target_bps,
            "meets_target": meets,
            "planned_pieces": sum(int(line["planned_pieces"]) for line in lines),
            "delivered_pieces": sum(int(line["delivered_pieces"]) for line in lines),
            "shortage_pieces": sum(int(line["shortage_pieces"]) for line in lines),
            "short_lines": sum(int(line["short_lines"]) for line in lines),
            "credits_count": int(credits["n"]) if credits else 0,
            "credits_cents": int(credits["total"]) if credits else 0,
            "credits_applied_cents": int(credits["applied"]) if credits else 0,
            "generated_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "customer": customer_code, "otif_bps": otif_bps},
    )
    for line in lines:
        insert_child_row(
            db,
            "portal_sla_lines",
            {"pack_id": pack_id, **{k: val for k, val in line.items() if k != "short_lines"}},
        )
    return get_pack(db, code)


def get_pack(db: Database, code: str) -> dict[str, object]:
    pack = fetch_coded(db, _SELECT, code, "portal SLA pack")
    lines = db.query(
        "SELECT delivery_code, site_code, scheduled_on, completed_on, on_time,"
        " in_full, planned_pieces, delivered_pieces, shortage_pieces"
        " FROM portal_sla_lines WHERE pack_id = ? ORDER BY scheduled_on, delivery_code",
        (pack["id"],),
    )
    return {**pack, "lines": lines}


def list_packs(
    db: Database,
    customer_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    if status is not None:
        status = v.require_choice(status, PACK_STATUSES, "status")
    return list_rows(db, _SELECT, "x.code", limit, ("cu.code", customer_code), ("x.status", status))


@mutation
def publish_pack(db: Database, actor: str, code: str, on: str) -> dict[str, object]:
    pack = fetch_coded(db, _SELECT, code, "portal SLA pack")
    check_transition(str(pack["status"]), "published", _TRANSITIONS, "SLA pack", code)
    if int(pack["deliveries"]) == 0:
        raise StateError(
            f"SLA pack {code} covers no completed deliveries;"
            " publishing it would read as perfect service"
        )
    record_status_change(db, actor, "portal_sla_packs", "portal_sla_pack", code, pack, "published")
    db.execute(
        "UPDATE portal_sla_packs SET published_by = ?, published_on = ? WHERE id = ?",
        (actor, v.parse_date(on, "on").isoformat(), pack["id"]),
    )
    audit(db, actor, "portal_sla_pack.publish", "portal_sla_pack", int(pack["id"]), {"code": code})
    return get_pack(db, code)
