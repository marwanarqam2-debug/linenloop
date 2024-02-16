"""Garment personalisation specs: embroidery and logo definitions.

A spec is the agreed artwork for one customer -- method, placement,
size, colours, the longest text it can carry, and what it costs
(setup once per order, unit price per garment, integer cents). A
spec starts as a draft, is approved by someone other than its
creator, and only an approved (active) spec can be ordered
against. Retiring a spec with open orders is refused, so artwork
never changes underneath work in production.
"""

from __future__ import annotations

import re

from linenloop import validation as v
from linenloop import workwear_common as w
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    check_transition,
    ensure_new_code,
    fetch_by_code,
    list_select,
)

METHODS = ("embroidery", "print", "heat_transfer", "woven_label")
PLACEMENTS = (
    "left_chest",
    "right_chest",
    "back",
    "left_sleeve",
    "right_sleeve",
    "collar",
    "leg",
    "other",
)
SPEC_STATUSES = ("draft", "active", "retired")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("retired",),
    "retired": (),
}
# Colour codes are operator catalogue codes (thread/print references),
# not free prose: comma-separated tokens, each plainly shaped.
_COLOUR_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,31}$")

_SELECT = (
    "SELECT s.*, cu.code AS customer_code FROM personalisation_specs s"
    " JOIN customers cu ON cu.id = s.customer_id"
)
OPEN_ORDER_STATUSES = ("draft", "pending_approval", "approved", "in_production")


def require_colours(colours: str) -> str:
    """Validate and normalise a comma-separated colour-code list."""
    tokens = [token.strip() for token in colours.split(",")]
    if not tokens or any(not token for token in tokens):
        raise ValidationError("colours must name at least one colour code")
    if len(tokens) > 12:
        raise ValidationError("colours may name at most 12 colour codes")
    for token in tokens:
        if not _COLOUR_RE.match(token):
            raise ValidationError(f"colour code is not plainly shaped: {token!r}")
    if len(set(tokens)) != len(tokens):
        raise ValidationError("colours names a colour code twice")
    return ",".join(tokens)


@mutation
def add_spec(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    name: str,
    method: str,
    placement: str,
    width_mm: int,
    height_mm: int,
    colours: str,
    max_chars: int,
    setup_cents: int,
    unit_cents: int,
) -> Row:
    """Create a draft spec; every dimension and price is stated.

    Width/height bounds are physical sanity (a 2-metre chest logo
    is a typo, not artwork), and embroidery text capacity is
    bounded by the width so ``max_chars`` cannot promise lettering
    the hoop cannot hold.
    """
    code = v.require_code(code)
    ensure_new_code(db, "personalisation_specs", code, "personalisation spec")
    customer = w.active_customer(db, customer_code)
    method = v.require_choice(method, METHODS, "method")
    width = w.require_count(width_mm, "width mm", 5, 600)
    height = w.require_count(height_mm, "height mm", 5, 600)
    chars = w.require_count(max_chars, "max chars", 0, 200)
    if method == "embroidery" and chars > width // 4:
        raise ValidationError(f"embroidery at {width}mm wide holds at most {width // 4} characters")
    cursor = db.execute(
        "INSERT INTO personalisation_specs (code, customer_id, name, method,"
        " placement, width_mm, height_mm, colours, max_chars, setup_cents,"
        " unit_cents, created_by, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            customer["id"],
            v.require_text(name, "name"),
            method,
            v.require_choice(placement, PLACEMENTS, "placement"),
            width,
            height,
            require_colours(colours),
            chars,
            w.require_cents(setup_cents, "setup price"),
            w.require_cents(unit_cents, "unit price"),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "personalisation_spec.add",
        "personalisation_spec",
        int(cursor.lastrowid or 0),
        {"code": code, "customer": customer_code, "method": method},
    )
    return get_spec(db, code)


def get_spec(db: Database, code: str) -> Row:
    return fetch_by_code(db, _SELECT + " WHERE s.code = ?", code, "spec", "spec code")


def active_spec(db: Database, code: str) -> Row:
    spec = get_spec(db, code)
    if spec["status"] != "active":
        raise StateError(f"spec {code} is {spec['status']}; only active specs take orders")
    return spec


def list_specs(
    db: Database,
    customer_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, SPEC_STATUSES)
    return list_select(
        db, _SELECT, "s.code", limit, ("cu.code", customer_code), ("s.status", status)
    )


@mutation
def set_spec_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Approve (draft -> active) or retire a spec.

    Approval is second-person: the creator cannot approve their own
    artwork. Retirement is refused while orders against the spec
    are still open.
    """
    status = v.require_choice(status, SPEC_STATUSES, "status")
    spec = get_spec(db, code)
    check_transition(str(spec["status"]), status, _TRANSITIONS, "spec", code)
    if status == "active" and actor == spec["created_by"]:
        raise StateError(f"spec {code} must be approved by someone other than its creator")
    if status == "retired":
        open_orders = db.query_one(
            "SELECT COUNT(*) AS n FROM personalisation_orders"
            " WHERE spec_id = ? AND status IN (?, ?, ?, ?)",
            (spec["id"], *OPEN_ORDER_STATUSES),
        )
        if open_orders and int(open_orders["n"]) > 0:
            raise ConflictError(
                f"spec {code} has {open_orders['n']} open order(s);"
                " finish or cancel them before retiring"
            )
    db.execute(
        "UPDATE personalisation_specs SET status = ?,"
        " approved_by = CASE WHEN ? = 'active' THEN ? ELSE approved_by END"
        " WHERE id = ?",
        (status, status, actor, spec["id"]),
    )
    db.audit(
        actor,
        "personalisation_spec.status",
        "personalisation_spec",
        int(spec["id"]),
        {"code": code, "from": spec["status"], "to": status},
    )
    return get_spec(db, code)


@mutation
def reprice_spec(
    db: Database,
    actor: str,
    code: str,
    setup_cents: int | None = None,
    unit_cents: int | None = None,
) -> Row:
    """Change a draft spec's prices; approved artwork keeps its price.

    Orders already priced from the spec are never repriced: their
    total was agreed when they were submitted.
    """
    if setup_cents is None and unit_cents is None:
        raise StateError("nothing to change: pass a setup and/or unit price")
    spec = get_spec(db, code)
    if spec["status"] != "draft":
        raise StateError(f"spec {code} is {spec['status']}; only drafts can be repriced")
    new_setup = (
        int(spec["setup_cents"])
        if setup_cents is None
        else w.require_cents(setup_cents, "setup price")
    )
    new_unit = (
        int(spec["unit_cents"]) if unit_cents is None else w.require_cents(unit_cents, "unit price")
    )
    db.execute(
        "UPDATE personalisation_specs SET setup_cents = ?, unit_cents = ? WHERE id = ?",
        (new_setup, new_unit, spec["id"]),
    )
    db.audit(
        actor,
        "personalisation_spec.reprice",
        "personalisation_spec",
        int(spec["id"]),
        {"code": code, "setup_cents": new_setup, "unit_cents": new_unit},
    )
    return get_spec(db, code)
