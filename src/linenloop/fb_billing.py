"""Central billing runs for restaurant groups.

A run prices one period for one group from the programmes actually
running at member sites: each active programme contributes its
derived daily cost (par x rental) for the service days it falls in
the period. The group fixed fee splits by stated member shares;
a stated discount bps comes off the usage subtotal, allocated back
to sites by cumulative rounding so site lines sum to the central
total to the cent. Lines snapshot every figure: finalising freezes
the run, and later par or share changes price the next period, not
this one. The run is a billing preparation -- invoicing itself
stays with the existing billing surface.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.fb_groups import group_members
from linenloop.fb_programmes import get_programme
from linenloop.foodbev_common import (
    bps_amount,
    fetch_group,
    require_bps,
    service_days_in_period,
    split_cumulative,
)
from linenloop.records import (
    check_transition,
    ensure_new_code,
    fetch_by_code,
    list_by_status,
    list_child_rows,
    record_status_change,
)

RUN_STATUSES = ("draft", "finalised", "cancelled")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("finalised", "cancelled"),
    "finalised": (),
    "cancelled": (),
}
_SELECT = (
    "SELECT r.*, g.code AS group_code FROM fb_billing_runs r"
    " JOIN restaurant_groups g ON g.id = r.group_id"
)


def _site_usage(db: Database, site_id: int, start: object, end: object) -> tuple[int, int]:
    """(usage cents, programme count) for active programmes at a site."""
    programmes = db.query(
        "SELECT code, service_weekdays FROM fb_programmes"
        " WHERE site_id = ? AND status = 'active' ORDER BY code",
        (site_id,),
    )
    usage = 0
    for stub in programmes:
        programme = get_programme(db, str(stub["code"]))
        days = service_days_in_period(
            str(stub["service_weekdays"]),
            v.parse_date(str(start), "period start"),
            v.parse_date(str(end), "period end"),
        )
        usage += int(programme["daily_cost_cents"]) * days
    return usage, len(programmes)


def _decorate(db: Database, row: Row) -> Row:
    lines = db.query(
        "SELECT l.*, cu.code AS customer_code, s.code AS site_code"
        " FROM fb_billing_lines l"
        " JOIN customers cu ON cu.id = l.customer_id"
        " JOIN customer_sites s ON s.id = l.site_id"
        " WHERE l.run_id = ? ORDER BY cu.code, s.code",
        (row["id"],),
    )
    row["lines"] = lines
    row["lines_total_cents"] = sum(int(ln["total_cents"]) for ln in lines)
    row["reconciled"] = row["lines_total_cents"] == int(row["total_cents"])
    return row


@mutation
def create_billing_run(
    db: Database,
    actor: str,
    code: str,
    group_code: str,
    period_start: str,
    period_end: str,
    discount_bps: int,
) -> Row:
    """Price a period. Refuses when shares are incomplete, when no
    member site runs a programme, or when the period overlaps a
    finalised run for the group (double-billing a month centrally
    is still double-billing)."""
    code = v.require_code(code)
    start, end = v.parse_period(period_start, period_end)
    if (end - start).days > 366:
        raise ValidationError("billing period spans more than a year; split the run")
    discount = require_bps(discount_bps, "discount basis points")
    group = fetch_group(db, group_code)
    if group["status"] != "active":
        raise StateError(f"group {group_code} is {group['status']}; billing needs active")
    members = group_members(db, int(group["id"]), active_only=True)
    if not members:
        raise ConflictError(f"group {group_code} has no active members to bill")
    share_total = sum(int(m["share_bps"]) for m in members)
    if share_total != 10000:
        raise ConflictError(
            f"group {group_code} shares total {share_total} bps, not 10000;"
            " state the missing share before billing"
        )
    overlap = db.query_one(
        "SELECT code FROM fb_billing_runs WHERE group_id = ? AND status = 'finalised'"
        " AND period_start <= ? AND period_end >= ?",
        (group["id"], end.isoformat(), start.isoformat()),
    )
    if overlap:
        raise ConflictError(
            f"billing run {overlap['code']} already finalised part of"
            f" {start}..{end} for {group_code}"
        )
    usage = [_site_usage(db, int(m["site_id"]), start, end) for m in members]
    if all(count == 0 for _, count in usage):
        raise ConflictError(
            f"no member site of {group_code} runs an active programme;"
            " there is nothing to bill centrally"
        )
    usage_cents = [amount for amount, _ in usage]
    usage_total = sum(usage_cents)
    discount_total = bps_amount(usage_total, discount)
    net_usage = usage_total - discount_total
    # Allocate the discounted usage back by gross usage weights, and
    # the fixed fee by stated shares; both cumulative so lines sum.
    net_shares = split_cumulative(net_usage, usage_cents) if usage_total else [0] * len(members)
    fee_shares = split_cumulative(
        int(group["fixed_fee_cents"]), [int(m["share_bps"]) for m in members]
    )
    total = net_usage + int(group["fixed_fee_cents"])
    ensure_new_code(db, "fb_billing_runs", code, "billing run")
    cursor = db.execute(
        "INSERT INTO fb_billing_runs (code, group_id, period_start, period_end,"
        " discount_bps, usage_cents, discount_cents, fixed_fee_cents, total_cents,"
        " actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            group["id"],
            start.isoformat(),
            end.isoformat(),
            discount,
            usage_total,
            discount_total,
            int(group["fixed_fee_cents"]),
            total,
            actor,
            utc_now(),
        ),
    )
    run_id = int(cursor.lastrowid or 0)
    for member, gross, net, fee in zip(members, usage_cents, net_shares, fee_shares, strict=True):
        db.execute(
            "INSERT INTO fb_billing_lines (run_id, customer_id, site_id, share_bps,"
            " usage_cents, discount_cents, fixed_fee_cents, total_cents)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                run_id,
                member["customer_id"],
                member["site_id"],
                member["share_bps"],
                gross,
                gross - net,
                fee,
                net + fee,
            ),
        )
    db.audit(
        actor,
        "fb_billing_run.create",
        "fb_billing_run",
        run_id,
        {"code": code, "group": group_code, "total_cents": total},
    )
    return get_billing_run(db, code)


def get_billing_run(db: Database, code: str) -> Row:
    return _decorate(db, fetch_by_code(db, _SELECT + " WHERE r.code = ?", code, "billing run"))


def list_billing_runs(
    db: Database, status: str | None = None, group_code: str | None = None, limit: int = 500
) -> list[Row]:
    rows = list_by_status(db, _SELECT, "r", RUN_STATUSES, status, limit)
    if group_code is not None:
        rows = [row for row in rows if row["group_code"] == group_code]
    return [_decorate(db, row) for row in rows]


@mutation
def set_billing_run_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, RUN_STATUSES, "status")
    row = fetch_by_code(db, _SELECT + " WHERE r.code = ?", code, "billing run")
    check_transition(str(row["status"]), status, _TRANSITIONS, "billing run", code)
    if status == "finalised":
        decorated = _decorate(db, dict(row))
        if not decorated["reconciled"]:
            raise ConflictError(
                f"billing run {code} lines total {decorated['lines_total_cents']}"
                f" but the run total is {row['total_cents']}; refusing to finalise"
            )
        if int(row["total_cents"]) <= 0:
            raise ConflictError(f"billing run {code} totals {row['total_cents']} cents")
        lines = list_child_rows(db, "fb_billing_lines", "run_id", int(row["id"]), 1000)
        if not lines:
            raise ConflictError(f"billing run {code} has no site lines")
    record_status_change(db, actor, "fb_billing_runs", "fb_billing_run", code, row, status)
    return get_billing_run(db, code)
