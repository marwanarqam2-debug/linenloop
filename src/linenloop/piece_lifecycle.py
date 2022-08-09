"""Piece lifecycle: scan events move one piece through its states.

The pooled stock ledger moves quantities; this module moves identity.
Each event kind names the states it may start from and the state it
lands in, and the context it must carry (a delivery scan names its
customer and site, a wash scan names its batch). A scan that disagrees
with where the piece is believed to be -- wrong site, wrong plant,
impossible transition -- is an anomaly to surface, never a silent
overwrite of the register: the piece stays where it was and the scan
is recorded as rejected by the caller.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from linenloop import validation as v
from linenloop.customers import get_customer
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.deliveries import get_delivery
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.laundry import get_batch
from linenloop.pieces import get_piece
from linenloop.plants import get_plant
from linenloop.sites import get_site

# event kind -> (allowed from-states, landing state)
EVENTS: dict[str, tuple[tuple[str, ...], str]] = {
    "dispatch": (("plant_clean",), "in_transit"),
    "deliver": (("in_transit", "plant_clean"), "at_customer"),
    "collect": (("at_customer",), "in_transit"),
    "receive_soiled": (("in_transit",), "plant_soiled"),
    "receive_clean": (("in_transit",), "plant_clean"),
    "wash_start": (("plant_soiled", "plant_clean"), "in_wash"),
    "wash_finish": (("in_wash",), "plant_clean"),
    "wash_fail": (("in_wash",), "repair"),
    "repair_send": (("plant_clean", "plant_soiled", "at_customer"), "repair"),
    "repair_return": (("repair",), "plant_clean"),
    "quarantine": (
        ("plant_clean", "plant_soiled", "at_customer", "in_transit", "repair"),
        "quarantine",
    ),
    "quarantine_release": (("quarantine",), "plant_soiled"),
    "mark_lost": (
        ("at_customer", "in_transit", "plant_clean", "plant_soiled"),
        "lost",
    ),
    "found": (("lost",), "plant_soiled"),
    "retire": (
        (
            "plant_clean",
            "plant_soiled",
            "repair",
            "quarantine",
            "at_customer",
            "lost",
        ),
        "retired",
    ),
}
EVENT_KINDS = tuple(EVENTS)

RETIREMENT_REASONS = (
    "worn_out",
    "wash_limit",
    "age_limit",
    "damaged",
    "stained",
    "lost_write_off",
    "obsolete",
    "other",
)


@dataclass(frozen=True)
class ScanContext:
    """Where a scan claims to happen; resolved once per import."""

    plant_id: int | None = None
    plant_code: str | None = None
    customer_id: int | None = None
    customer_code: str | None = None
    site_id: int | None = None
    site_code: str | None = None
    batch_id: int | None = None
    batch_code: str | None = None
    batch_program: str | None = None
    batch_plant_id: int | None = None
    delivery_id: int | None = None
    delivery_code: str | None = None
    delivery_customer_id: int | None = None


def resolve_context(
    db: Database,
    plant_code: str | None = None,
    customer_code: str | None = None,
    site_code: str | None = None,
    batch_code: str | None = None,
    delivery_code: str | None = None,
) -> ScanContext:
    """Resolve context codes to ids, refusing inconsistent combinations.

    A site scan without its customer, or a delivery for another
    customer than the scan claims, is an operator error in the import
    header -- it fails the whole import rather than marking every tag
    anomalous.
    """
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else None
    customer_id = int(get_customer(db, customer_code)["id"]) if customer_code else None
    site_id = None
    if site_code:
        if not customer_code:
            raise ValidationError("a site scan needs its customer code too")
        site_id = int(get_site(db, customer_code, site_code)["id"])
    batch_id = batch_program = None
    batch_plant_id = None
    if batch_code:
        batch = get_batch(db, batch_code)
        batch_id = int(batch["id"])
        batch_program = str(batch["program"])
        batch_plant_id = int(batch["plant_id"]) if batch["plant_id"] else None
        if plant_id is not None and batch_plant_id is not None and plant_id != batch_plant_id:
            raise ConflictError(f"batch {batch_code} is at another plant than {plant_code}")
    delivery_id = delivery_customer_id = None
    if delivery_code:
        delivery = get_delivery(db, delivery_code)
        delivery_id = int(delivery["id"])
        contract = db.query_one(
            "SELECT customer_id, site_id FROM contracts WHERE id = ?",
            (delivery["contract_id"],),
        )
        delivery_customer_id = int(contract["customer_id"]) if contract else None
        if customer_id is not None and delivery_customer_id != customer_id:
            raise ConflictError(
                f"delivery {delivery_code} serves another customer than {customer_code}"
            )
        if customer_id is None:
            customer_id = delivery_customer_id
        if site_id is None and contract and contract["site_id"]:
            site_id = int(contract["site_id"])
    return ScanContext(
        plant_id=plant_id,
        plant_code=plant_code,
        customer_id=customer_id,
        customer_code=customer_code,
        site_id=site_id,
        site_code=site_code,
        batch_id=batch_id,
        batch_code=batch_code,
        batch_program=batch_program,
        batch_plant_id=batch_plant_id,
        delivery_id=delivery_id,
        delivery_code=delivery_code,
        delivery_customer_id=delivery_customer_id,
    )


def classify_event(
    db: Database, piece: Row, event_kind: str, context: ScanContext
) -> tuple[str, str]:
    """Judge one scan against the register: (outcome, detail).

    Outcomes: ``accepted``, ``illegal_transition``, ``wrong_site``,
    ``wrong_plant``, ``wrong_programme``. Pure judgement, no writes, so
    bulk import and single scans share exactly one rule set.
    """
    allowed, _target = EVENTS[event_kind]
    status = str(piece["status"])
    if status not in allowed:
        return (
            "illegal_transition",
            f"piece is {status}; {event_kind} needs {' or '.join(allowed)}",
        )
    if event_kind in ("deliver", "collect"):
        if context.customer_id is None:
            return ("wrong_site", f"{event_kind} scan names no customer")
        if (
            piece["customer_id"] is not None
            and int(piece["customer_id"]) != context.customer_id
            and status == "at_customer"
        ):
            return (
                "wrong_site",
                f"piece is at customer {piece['customer_code']}, "
                f"scan claims {context.customer_code}",
            )
        if (
            event_kind == "collect"
            and piece["site_id"] is not None
            and context.site_id is not None
            and int(piece["site_id"]) != context.site_id
        ):
            return (
                "wrong_site",
                f"piece is at site {piece['site_code']}, scan claims {context.site_code}",
            )
    if event_kind in ("receive_soiled", "receive_clean", "wash_start", "wash_finish"):
        plant_id = context.plant_id or context.batch_plant_id
        if (
            plant_id is not None
            and piece["plant_id"] is not None
            and int(piece["plant_id"]) != plant_id
            and status in ("plant_clean", "plant_soiled", "in_wash")
        ):
            return (
                "wrong_plant",
                f"piece belongs to plant {piece['plant_code']}, scan is elsewhere",
            )
    if event_kind == "wash_start":
        if context.batch_id is None:
            return ("wrong_programme", "wash_start scan names no batch")
        item = db.query_one("SELECT wash_program FROM items WHERE id = ?", (piece["item_id"],))
        if item and str(item["wash_program"]) != context.batch_program:
            return (
                "wrong_programme",
                f"item washes on {item['wash_program']}, "
                f"batch {context.batch_code} runs {context.batch_program}",
            )
    if (
        event_kind == "wash_finish"
        and context.batch_id is not None
        and piece["batch_id"] is not None
        and int(piece["batch_id"]) != context.batch_id
    ):
        return (
            "wrong_plant",
            f"piece is in batch {piece['batch_code']}, scan claims {context.batch_code}",
        )
    return ("accepted", "")


def _location_label(event_kind: str, target: str, context: ScanContext) -> str:
    if target == "at_customer":
        suffix = f"/{context.site_code}" if context.site_code else ""
        return f"customer:{context.customer_code}{suffix}"
    if target in ("plant_clean", "plant_soiled", "in_wash", "repair", "quarantine"):
        return f"plant:{context.plant_code}" if context.plant_code else "plant"
    if target == "in_transit":
        return f"transit:{context.delivery_code}" if context.delivery_code else "transit"
    return target


def apply_event(
    db: Database,
    actor: str,
    piece: Row,
    event_kind: str,
    context: ScanContext,
    scanned_at: str,
    note: str = "",
    source: str = "manual",
) -> Row:
    """Write one accepted event and move the piece. Caller checked rules."""
    _allowed, target = EVENTS[event_kind]
    status = str(piece["status"])
    plant_id = context.plant_id or context.batch_plant_id or piece["plant_id"]
    customer_id = context.customer_id if target == "at_customer" else None
    if event_kind in ("collect", "mark_lost", "retire") and status == "at_customer":
        customer_id = piece["customer_id"]
    site_id = context.site_id if target == "at_customer" else None
    if event_kind in ("collect", "mark_lost") and status == "at_customer":
        site_id = piece["site_id"]
    batch_id = context.batch_id if target == "in_wash" else None
    if event_kind in ("wash_finish", "wash_fail"):
        batch_id = piece["batch_id"]
    delivery_id = context.delivery_id
    wash_delta = 1 if event_kind == "wash_finish" else 0
    retired_on = scanned_at[:10] if target == "retired" else piece["retired_on"]
    reason = note if target == "retired" else piece["retirement_reason"]
    db.execute(
        "UPDATE pieces SET status = ?, plant_id = ?, customer_id = ?, site_id = ?,"
        " batch_id = ?, delivery_id = ?, wash_count = wash_count + ?,"
        " last_scan_at = ?, last_location = ?, retired_on = ?, retirement_reason = ?"
        " WHERE id = ?",
        (
            target,
            plant_id if target != "at_customer" else piece["plant_id"],
            customer_id,
            site_id,
            batch_id if target == "in_wash" else None,
            delivery_id,
            wash_delta,
            scanned_at,
            _location_label(event_kind, target, context),
            retired_on,
            reason,
            piece["id"],
        ),
    )
    db.execute(
        "INSERT INTO piece_events (piece_id, event_kind, from_status, to_status,"
        " plant_id, customer_id, site_id, batch_id, delivery_id, scanned_at,"
        " actor, source, note, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            piece["id"],
            event_kind,
            status,
            target,
            plant_id,
            customer_id,
            site_id,
            batch_id,
            delivery_id,
            scanned_at,
            actor,
            source,
            v.optional_text(note, "note", 500),
            utc_now(),
        ),
    )
    if event_kind == "mark_lost":
        _open_loss(db, actor, piece, scanned_at)
    if event_kind == "found":
        db.execute(
            "UPDATE piece_losses SET status = 'recovered', recovered_on = ?"
            " WHERE piece_id = ? AND status = 'declared'",
            (scanned_at[:10], piece["id"]),
        )
    db.audit(
        actor,
        f"piece.{event_kind}",
        "piece",
        int(piece["id"]),
        {"tag": piece["tag"], "from": status, "to": target},
    )
    return get_piece(db, str(piece["tag"]))


def _open_loss(db: Database, actor: str, piece: Row, scanned_at: str) -> None:
    item = db.query_one("SELECT replacement_cents FROM items WHERE id = ?", (piece["item_id"],))
    last_seen = piece["last_scan_at"]
    days = 0
    if last_seen:
        days = max(
            0,
            (date.fromisoformat(scanned_at[:10]) - date.fromisoformat(str(last_seen)[:10])).days,
        )
    db.execute(
        "INSERT INTO piece_losses (piece_id, customer_id, site_id, declared_on,"
        " last_seen_at, days_missing, replacement_cents, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            piece["id"],
            piece["customer_id"],
            piece["site_id"],
            scanned_at[:10],
            last_seen,
            days,
            int(item["replacement_cents"]) if item else 0,
            actor,
            utc_now(),
        ),
    )


@mutation
def move_piece(
    db: Database,
    actor: str,
    tag: str,
    event_kind: str,
    plant_code: str | None = None,
    customer_code: str | None = None,
    site_code: str | None = None,
    batch_code: str | None = None,
    delivery_code: str | None = None,
    scanned_at: str | None = None,
    note: str = "",
) -> Row:
    """Move one piece by a named event; anomalies raise, nothing moves."""
    event_kind = v.require_choice(event_kind, EVENT_KINDS, "event kind")
    if event_kind == "retire":
        note = v.require_choice(note, RETIREMENT_REASONS, "retirement reason")
    piece = get_piece(db, tag)
    context = resolve_context(db, plant_code, customer_code, site_code, batch_code, delivery_code)
    outcome, detail = classify_event(db, piece, event_kind, context)
    if outcome != "accepted":
        raise StateError(f"cannot {event_kind} piece {tag}: {detail}")
    stamp = v.parse_moment(scanned_at, "scanned at").isoformat() if scanned_at else utc_now()
    if piece["last_scan_at"] and stamp < str(piece["last_scan_at"]):
        raise ConflictError(
            f"scan at {stamp} is before the piece's last scan "
            f"{piece['last_scan_at']}; clocks or tags are wrong"
        )
    return apply_event(db, actor, piece, event_kind, context, stamp, note)


def piece_history(db: Database, tag: str, limit: int = 500) -> list[Row]:
    """Every recorded event for one piece, oldest first."""
    piece = get_piece(db, tag)
    v.require_int(limit, "limit", 1, 10000)
    return db.query(
        "SELECT e.*, pl.code AS plant_code, cu.code AS customer_code,"
        " s.code AS site_code, b.code AS batch_code, d.code AS delivery_code"
        " FROM piece_events e"
        " LEFT JOIN plants pl ON pl.id = e.plant_id"
        " LEFT JOIN customers cu ON cu.id = e.customer_id"
        " LEFT JOIN customer_sites s ON s.id = e.site_id"
        " LEFT JOIN wash_batches b ON b.id = e.batch_id"
        " LEFT JOIN deliveries d ON d.id = e.delivery_id"
        " WHERE e.piece_id = ? ORDER BY e.scanned_at, e.id LIMIT ?",
        (piece["id"], limit),
    )
