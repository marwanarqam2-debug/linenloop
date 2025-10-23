"""Piece scan classification: events, context and anomaly checks.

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

from linenloop.customers import get_customer
from linenloop.db import Database, Row
from linenloop.deliveries import get_delivery
from linenloop.errors import ConflictError, ValidationError
from linenloop.laundry import get_batch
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
