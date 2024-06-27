"""Cross-entity food-and-beverage reports.

The scorecard is the one place the vertical's signals meet: par
and daily cost from programmes, missing rate from service days,
loss charges, the latest hygiene outcome with open actions, chef
exchanges overdue and heavy-soil share. Each figure comes from its
owning module's arithmetic so the scorecard cannot drift from the
detail reports; undefined rates (nothing issued, no audit yet) are
``None``, stated rather than dressed as zero.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.fb_chef import overdue_exchanges
from linenloop.fb_groups import get_group
from linenloop.fb_hygiene_actions import overdue_actions
from linenloop.fb_loss import loss_summary
from linenloop.fb_programmes import list_programmes
from linenloop.foodbev_common import active_site, ratio_bps, round_div


def site_scorecard(
    db: Database, customer_code: str, site_code: str, period_start: str, period_end: str
) -> dict[str, object]:
    start, end = v.parse_period(period_start, period_end)
    site = active_site(db, customer_code, site_code)
    programmes = [
        p
        for p in list_programmes(db, limit=10000)
        if int(p["site_id"]) == int(site["id"]) and p["status"] in ("active", "paused")
    ]
    service = db.query_one(
        "SELECT COALESCE(SUM(d.covers_actual), 0) AS covers,"
        " COALESCE(SUM(d.sets_issued), 0) AS issued,"
        " COALESCE(SUM(d.missing_pieces), 0) AS missing,"
        " COALESCE(SUM(d.status = 'open'), 0) AS open_days"
        " FROM fb_service_days d JOIN fb_programmes p ON p.id = d.programme_id"
        " WHERE p.site_id = ? AND d.service_on BETWEEN ? AND ?",
        (site["id"], start.isoformat(), end.isoformat()),
    )
    service = service or {}
    latest_audit = db.query_one(
        "SELECT code, outcome, score_bps, completed_on FROM hygiene_audits"
        " WHERE site_id = ? AND status = 'completed'"
        " ORDER BY completed_on DESC, id DESC LIMIT 1",
        (site["id"],),
    )
    open_actions = db.query_one(
        "SELECT COUNT(*) AS n FROM hygiene_actions act"
        " JOIN hygiene_audits a ON a.id = act.audit_id"
        " WHERE a.site_id = ? AND act.status = 'open'",
        (site["id"],),
    )
    soil = db.query_one(
        "SELECT COALESCE(SUM(a.pieces), 0) AS pieces,"
        " COALESCE(SUM(CASE WHEN a.grade IN ('heavy', 'grease_caked')"
        " THEN a.pieces END), 0) AS heavy_pieces,"
        " COALESCE(SUM(a.surcharge_cents), 0) AS surcharge_cents"
        " FROM soil_assessments a JOIN fb_programmes p ON p.id = a.programme_id"
        " WHERE p.site_id = ? AND a.assessed_on BETWEEN ? AND ?"
        " AND a.status <> 'rejected'",
        (site["id"], start.isoformat(), end.isoformat()),
    )
    soil = soil or {}
    losses = loss_summary(db, customer_code, site_code, period_start, period_end)
    overdue_chef = [
        row
        for row in overdue_exchanges(db, end.isoformat(), limit=10000)
        if int(row["site_id"]) == int(site["id"])
    ]
    issued = int(service["issued"])
    attention: list[str] = []
    if int(service["open_days"]):
        attention.append("open_service_days")
    if latest_audit is None:
        attention.append("no_completed_hygiene_audit")
    elif latest_audit["outcome"] != "pass":
        attention.append(f"hygiene_{latest_audit['outcome']}")
    if open_actions and int(open_actions["n"]):
        attention.append("open_corrective_actions")
    if overdue_chef:
        attention.append("chef_exchanges_overdue")
    if losses["disputed_cents"]:
        attention.append("disputed_losses")
    return {
        "customer_code": customer_code,
        "site_code": site_code,
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "programmes": [str(p["code"]) for p in programmes],
        "par_total_pieces": sum(int(p["par_total_pieces"]) for p in programmes),
        "daily_cost_cents": sum(int(p["daily_cost_cents"]) for p in programmes),
        "covers_actual": int(service["covers"]),
        "pieces_issued": issued,
        "missing_pieces": int(service["missing"]),
        "missing_bps": ratio_bps(int(service["missing"]), issued) if issued else None,
        "open_service_days": int(service["open_days"]),
        "latest_hygiene": latest_audit,
        "open_corrective_actions": int(open_actions["n"]) if open_actions else 0,
        "chef_exchanges_overdue": len(overdue_chef),
        "heavy_soil_bps": (
            ratio_bps(int(soil["heavy_pieces"]), int(soil["pieces"]))
            if int(soil["pieces"])
            else None
        ),
        "soil_surcharge_cents": int(soil["surcharge_cents"]),
        "loss_charged_cents": losses["charged_cents"],
        "loss_pending_cents": losses["pending_cents"],
        "loss_disputed_cents": losses["disputed_cents"],
        "attention": attention,
    }


def group_summary(db: Database, group_code: str, as_of: str) -> dict[str, object]:
    """Group posture: members, shares, latest billing, overdue work
    at member sites (hygiene actions and chef exchanges)."""
    day = v.parse_date(as_of, "as-of date")
    group = get_group(db, group_code)
    members = [m for m in group["members"] if m["status"] == "active"]
    member_site_ids = {int(m["site_id"]) for m in members}
    latest_run = db.query_one(
        "SELECT code, status, period_start, period_end, total_cents"
        " FROM fb_billing_runs WHERE group_id = ? AND status <> 'cancelled'"
        " ORDER BY period_end DESC, id DESC LIMIT 1",
        (group["id"],),
    )
    actions = [
        row
        for row in overdue_actions(db, day.isoformat(), limit=10000)
        if _audit_site_id(db, int(row["audit_id"])) in member_site_ids
    ]
    chef = [
        row
        for row in overdue_exchanges(db, day.isoformat(), limit=10000)
        if int(row["site_id"]) in member_site_ids
    ]
    programmes = db.query_one(
        "SELECT COUNT(*) AS n FROM fb_programmes p"
        " JOIN restaurant_group_sites m ON m.site_id = p.site_id"
        " WHERE m.group_id = ? AND m.status = 'active' AND p.status = 'active'",
        (group["id"],),
    )
    return {
        "group_code": group_code,
        "status": group["status"],
        "billing_customer_code": group["billing_customer_code"],
        "active_members": len(members),
        "share_bps_total": group["share_bps_total"],
        "shares_complete": group["shares_complete"],
        "fixed_fee_cents": group["fixed_fee_cents"],
        "active_programmes": int(programmes["n"]) if programmes else 0,
        "latest_billing_run": latest_run,
        "overdue_hygiene_actions": len(actions),
        "chef_exchanges_overdue": len(chef),
        "as_of": day.isoformat(),
    }


def _audit_site_id(db: Database, audit_id: int) -> int:
    row = db.query_one("SELECT site_id FROM hygiene_audits WHERE id = ?", (audit_id,))
    return int(row["site_id"]) if row else -1


def programme_ranking(db: Database, limit: int = 500) -> list[Row]:
    """Active programmes by daily cost, dearest first -- where a par
    review buys the most."""
    v.require_int(limit, "limit", 1, 10000)
    rows: list[Row] = [
        {
            "code": p["code"],
            "customer_code": p["customer_code"],
            "site_code": p["site_code"],
            "covers_per_day": p["covers_per_day"],
            "par_total_pieces": p["par_total_pieces"],
            "daily_cost_cents": p["daily_cost_cents"],
            "cost_per_cover_cents": (
                round_div(int(p["daily_cost_cents"]), int(p["covers_per_day"]))
                if int(p["covers_per_day"])
                else None
            ),
        }
        for p in list_programmes(db, status="active", limit=10000)
    ]
    rows.sort(key=lambda r: (-int(r["daily_cost_cents"]), str(r["code"])))
    return rows[:limit]
