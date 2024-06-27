"""Loss and breakage per restaurant site.

Napkins walk, glasses break, cloths come back stained beyond
recovery. Each event names the programme, item, quantity and the
liability share the site bears; the charge is quantity x the
item's replacement cost at report time x that share, rounded
half-up once and snapshotted, so a later catalogue price change
cannot reprice an old loss. The state machine keeps money honest:
reported -> confirmed -> charged, with disputed and waived (reason
required) as the only side exits. Loss rate is measured against
pieces actually issued on service days, not against par.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.fb_programmes import programme_lines
from linenloop.foodbev_common import (
    active_site,
    bps_amount,
    fetch_programme,
    ratio_bps,
    require_bps,
    require_count,
)
from linenloop.records import (
    check_transition,
    ensure_new_code,
    fetch_by_code,
    list_by_status,
    record_status_change,
)

LOSS_KINDS = ("lost", "broken", "stained_writeoff", "theft")
LOSS_STATUSES = ("reported", "confirmed", "charged", "disputed", "waived")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "reported": ("confirmed", "disputed", "waived"),
    "confirmed": ("charged", "disputed", "waived"),
    "disputed": ("confirmed", "waived"),
    "charged": (),
    "waived": (),
}
_SELECT = (
    "SELECT e.*, p.code AS programme_code, i.code AS item_code,"
    " cu.code AS customer_code, s.code AS site_code FROM fb_loss_events e"
    " JOIN fb_programmes p ON p.id = e.programme_id"
    " JOIN items i ON i.id = e.item_id"
    " JOIN customers cu ON cu.id = p.customer_id"
    " JOIN customer_sites s ON s.id = p.site_id"
)


@mutation
def report_loss(
    db: Database,
    actor: str,
    code: str,
    programme_code: str,
    item_code: str,
    kind: str,
    quantity: int,
    occurred_on: str,
    discovered_on: str,
    charge_bps: int,
) -> Row:
    """Report a loss. The liability share is explicit: 10000 bps is
    full replacement, 0 is a stated goodwill write-off, and neither
    is assumed."""
    code = v.require_code(code)
    kind = v.require_choice(kind, LOSS_KINDS, "loss kind")
    qty = require_count(quantity, "quantity", 1, 1000000)
    share = require_bps(charge_bps, "charge basis points")
    occurred = v.parse_date(occurred_on, "occurred date")
    discovered = v.parse_date(discovered_on, "discovered date")
    if discovered < occurred:
        raise ValidationError("discovered date must not be before the occurred date")
    programme = fetch_programme(db, programme_code)
    if programme["status"] == "ended":
        raise StateError(f"programme {programme_code} has ended; report against its successor")
    line = next(
        (ln for ln in programme_lines(db, int(programme["id"])) if ln["item_code"] == item_code),
        None,
    )
    if line is None:
        raise ConflictError(
            f"programme {programme_code} has no line for {item_code};"
            " a site cannot lose what it was never issued"
        )
    unit = int(line["replacement_cents"])
    if unit == 0:
        raise ConflictError(f"item {item_code} has no replacement cost; price it before charging")
    charge = bps_amount(qty * unit, share)
    ensure_new_code(db, "fb_loss_events", code, "loss event")
    cursor = db.execute(
        "INSERT INTO fb_loss_events (code, programme_id, item_id, kind, quantity,"
        " occurred_on, discovered_on, unit_replacement_cents, charge_bps, charge_cents,"
        " actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            programme["id"],
            line["item_id"],
            kind,
            qty,
            occurred.isoformat(),
            discovered.isoformat(),
            unit,
            share,
            charge,
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "fb_loss.report",
        "fb_loss_event",
        int(cursor.lastrowid or 0),
        {"code": code, "kind": kind, "quantity": qty, "charge_cents": charge},
    )
    return get_loss(db, code)


def get_loss(db: Database, code: str) -> Row:
    return fetch_by_code(db, _SELECT + " WHERE e.code = ?", code, "loss event")


def list_losses(
    db: Database, status: str | None = None, programme_code: str | None = None, limit: int = 500
) -> list[Row]:
    rows = list_by_status(db, _SELECT, "e", LOSS_STATUSES, status, limit)
    if programme_code is not None:
        rows = [row for row in rows if row["programme_code"] == programme_code]
    return rows


@mutation
def set_loss_status(db: Database, actor: str, code: str, status: str, reason: str = "") -> Row:
    """Move a loss event; waiving or disputing needs a stated reason,
    and charging a zero-share event is refused as a no-op bill."""
    status = v.require_choice(status, LOSS_STATUSES, "status")
    row = fetch_by_code(db, _SELECT + " WHERE e.code = ?", code, "loss event")
    check_transition(str(row["status"]), status, _TRANSITIONS, "loss event", code)
    note = v.optional_text(reason, "reason", 300)
    if status in ("waived", "disputed") and not note:
        raise ValidationError(f"a reason is required to mark a loss {status}")
    if status == "charged" and int(row["charge_cents"]) == 0:
        raise ConflictError(f"loss {code} charges 0 cents; waive it instead of billing nothing")
    if note:
        db.execute("UPDATE fb_loss_events SET resolution_note = ? WHERE id = ?", (note, row["id"]))
    record_status_change(db, actor, "fb_loss_events", "fb_loss_event", code, row, status)
    return get_loss(db, code)


def loss_summary(
    db: Database, customer_code: str, site_code: str, period_start: str, period_end: str
) -> dict[str, object]:
    """Per-site loss over a period, rated against issued pieces.

    Waived events count in the rate (the pieces still vanished) but
    not in charges; disputed events are listed separately because
    their money is not yet anybody's.
    """
    start, end = v.parse_period(period_start, period_end)
    if (end - start).days > 366:
        raise ValidationError("period spans more than a year; split the report")
    site = active_site(db, customer_code, site_code)
    row = db.query_one(
        "SELECT COALESCE(SUM(e.quantity), 0) AS pieces,"
        " COALESCE(SUM(CASE WHEN e.status = 'charged' THEN e.charge_cents END), 0)"
        " AS charged_cents,"
        " COALESCE(SUM(CASE WHEN e.status IN ('reported', 'confirmed')"
        " THEN e.charge_cents END), 0) AS pending_cents,"
        " COALESCE(SUM(CASE WHEN e.status = 'disputed' THEN e.charge_cents END), 0)"
        " AS disputed_cents,"
        " COUNT(*) AS events FROM fb_loss_events e"
        " JOIN fb_programmes p ON p.id = e.programme_id"
        " WHERE p.site_id = ? AND e.occurred_on BETWEEN ? AND ?",
        (site["id"], start.isoformat(), end.isoformat()),
    )
    row = row or {}
    issued_row = db.query_one(
        "SELECT COALESCE(SUM(d.sets_issued), 0) AS issued FROM fb_service_days d"
        " JOIN fb_programmes p ON p.id = d.programme_id"
        " WHERE p.site_id = ? AND d.service_on BETWEEN ? AND ?",
        (site["id"], start.isoformat(), end.isoformat()),
    )
    issued = int(issued_row["issued"]) if issued_row else 0
    by_kind = db.query(
        "SELECT e.kind, SUM(e.quantity) AS pieces, SUM(e.charge_cents) AS charge_cents"
        " FROM fb_loss_events e JOIN fb_programmes p ON p.id = e.programme_id"
        " WHERE p.site_id = ? AND e.occurred_on BETWEEN ? AND ?"
        " GROUP BY e.kind ORDER BY e.kind",
        (site["id"], start.isoformat(), end.isoformat()),
    )
    return {
        "customer_code": customer_code,
        "site_code": site_code,
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "events": int(row["events"]),
        "pieces_lost": int(row["pieces"]),
        "pieces_issued": issued,
        "loss_bps": ratio_bps(int(row["pieces"]), issued) if issued else None,
        "charged_cents": int(row["charged_cents"]),
        "pending_cents": int(row["pending_cents"]),
        "disputed_cents": int(row["disputed_cents"]),
        "by_kind": by_kind,
    }
