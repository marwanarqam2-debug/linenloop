"""Shared agreement lifecycle for consignment and VMI.

Both agreement kinds bind a supplier, a consumable and optionally a
plant, move draft -> active <-> suspended -> closed, and refuse to
close while obligations remain. The close guard itself differs
(held stock/payables vs open proposals), so it is injected; every
other step -- party resolution, sku mapping, listing, transition,
audit -- is written once here. Table and alias identifiers come
from the caller's closed spec, never from user input.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from linenloop import validation as v
from linenloop.consumables import get_consumable
from linenloop.db import Database, Row
from linenloop.errors import ConflictError, StateError
from linenloop.plants import get_plant
from linenloop.records import check_transition
from linenloop.suppliers import get_supplier_product, require_active_supplier

AGREEMENT_STATUSES = ("draft", "active", "suspended", "closed")
TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "closed"),
    "active": ("suspended", "closed"),
    "suspended": ("active", "closed"),
    "closed": (),
}


@dataclass(frozen=True)
class AgreementSpec:
    table: str
    alias: str
    label: str
    audit_prefix: str
    entity: str
    select: str


def resolve_parties(
    db: Database,
    supplier_code: str,
    consumable_code: str,
    plant_code: str | None,
    sku: str,
) -> tuple[Row, Row, int | None]:
    """Validate supplier/consumable/plant/sku; return their rows."""
    supplier = require_active_supplier(db, supplier_code)
    consumable = get_consumable(db, consumable_code)
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else None
    if sku:
        product = get_supplier_product(db, supplier_code, sku)
        if int(product["consumable_id"] or 0) != int(consumable["id"]):
            raise ConflictError(f"sku {sku} does not map to consumable {consumable_code}")
    return supplier, consumable, plant_id


def list_agreements(
    db: Database,
    spec: AgreementSpec,
    status: str | None,
    supplier_code: str | None,
    limit: int,
) -> list[Row]:
    checked = v.check_listing(limit, status, AGREEMENT_STATUSES)
    return db.query(
        f"{spec.select} WHERE (? IS NULL OR {spec.alias}.status = ?)"
        f" AND (? IS NULL OR s.code = ?) ORDER BY {spec.alias}.code LIMIT ?",
        (checked, checked, supplier_code, supplier_code, limit),
    )


def set_agreement_status(
    db: Database,
    spec: AgreementSpec,
    actor: str,
    code: str,
    status: str,
    agreement: Row,
    close_guard: Callable[[Row], None],
) -> None:
    """Transition an agreement, running the caller's close guard."""
    checked = v.require_choice(status, AGREEMENT_STATUSES, "status")
    check_transition(str(agreement["status"]), checked, TRANSITIONS, spec.label, code)
    if checked == "closed":
        close_guard(agreement)
    db.execute(
        f"UPDATE {spec.table} SET status = ? WHERE id = ?",  # noqa: S608
        (checked, agreement["id"]),
    )
    db.audit(
        actor,
        f"{spec.audit_prefix}.status",
        spec.entity,
        int(agreement["id"]),
        {"code": code, "from": agreement["status"], "to": checked},
    )


def require_active(spec: AgreementSpec, agreement: Row, code: str, verb: str) -> Row:
    if agreement["status"] != "active":
        raise StateError(f"{spec.label} {code} is {agreement['status']}; {verb}")
    return agreement


class AgreementLister(Protocol):
    def __call__(
        self,
        db: Database,
        status: str | None = None,
        supplier_code: str | None = None,
        limit: int = 500,
    ) -> list[Row]: ...


def agreement_lister(spec: AgreementSpec) -> AgreementLister:
    """The list function for one agreement kind, bound to its spec."""

    def list_for(
        db: Database,
        status: str | None = None,
        supplier_code: str | None = None,
        limit: int = 500,
    ) -> list[Row]:
        return list_agreements(db, spec, status, supplier_code, limit)

    return list_for
