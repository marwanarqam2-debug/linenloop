"""Rental price resolution: which price applies, and why.

Precedence, highest first:

1. a contract-line override — the price negotiated for that item on that
   contract, whatever any card says;
2. the rate card assigned to the contract on the delivery date, at the
   highest volume tier the delivered quantity reaches;
3. the catalogue price.

A card that has no line for the item, or whose smallest tier is above the
delivered quantity, does not price that delivery and resolution falls
through to the catalogue. The resolver preloads overrides, assignments,
tiers and catalogue prices in four set-based queries so invoice
generation never queries per delivery line.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from linenloop.db import Database
from linenloop.validation import parse_date

PRICE_SOURCES = ("contract_override", "rate_card", "catalogue")


@dataclass(frozen=True)
class PriceQuote:
    cents: int
    source: str
    card_code: str | None = None


@dataclass(frozen=True)
class _Assignment:
    contract_id: int
    card_id: int
    card_code: str
    effective_from: date
    effective_to: date | None


class PricingResolver:
    """Preloaded price tables for resolving many deliveries at once."""

    def __init__(
        self,
        overrides: dict[tuple[int, int], int],
        assignments: list[_Assignment],
        tiers: dict[tuple[int, int], list[tuple[int, int]]],
        catalogue: dict[int, int],
    ) -> None:
        self._overrides = overrides
        self._assignments = assignments
        self._tiers = tiers
        self._catalogue = catalogue

    @classmethod
    def from_db(cls, db: Database) -> PricingResolver:
        overrides = {
            (int(row["contract_id"]), int(row["item_id"])): int(row["rental_cents"])
            for row in db.query(
                "SELECT contract_id, item_id, rental_cents FROM contract_lines"
                " WHERE rental_cents IS NOT NULL"
            )
        }
        assignments = [
            _Assignment(
                contract_id=int(row["contract_id"]),
                card_id=int(row["rate_card_id"]),
                card_code=str(row["card_code"]),
                effective_from=parse_date(str(row["effective_from"])),
                effective_to=(
                    parse_date(str(row["effective_to"])) if row["effective_to"] else None
                ),
            )
            for row in db.query(
                "SELECT cra.contract_id, cra.rate_card_id, rc.code AS card_code,"
                " cra.effective_from, cra.effective_to FROM contract_rate_cards cra"
                " JOIN rate_cards rc ON rc.id = cra.rate_card_id"
                " ORDER BY cra.contract_id, cra.effective_from"
            )
        ]
        tiers: dict[tuple[int, int], list[tuple[int, int]]] = {}
        for row in db.query(
            "SELECT card_id, item_id, min_quantity, rental_cents FROM rate_card_lines"
            " ORDER BY card_id, item_id, min_quantity"
        ):
            key = (int(row["card_id"]), int(row["item_id"]))
            tiers.setdefault(key, []).append((int(row["min_quantity"]), int(row["rental_cents"])))
        catalogue = {
            int(row["id"]): int(row["rental_cents"])
            for row in db.query("SELECT id, rental_cents FROM items")
        }
        return cls(overrides, assignments, tiers, catalogue)

    def resolve(self, contract_id: int, item_id: int, on_date: date, quantity: int) -> PriceQuote:
        override = self._overrides.get((contract_id, item_id))
        if override is not None:
            return PriceQuote(override, "contract_override")
        for assignment in self._assignments:
            if assignment.contract_id != contract_id:
                continue
            if on_date < assignment.effective_from:
                continue
            if assignment.effective_to is not None and on_date > assignment.effective_to:
                continue
            applicable = [
                cents
                for min_quantity, cents in self._tiers.get((assignment.card_id, item_id), [])
                if quantity >= min_quantity
            ]
            if applicable:
                # Tiers are stored ascending, so the last applicable tier
                # is the highest volume threshold the quantity reaches.
                return PriceQuote(applicable[-1], "rate_card", assignment.card_code)
            break  # assignments never overlap: this was the card for the day
        return PriceQuote(self._catalogue[item_id], "catalogue")


def resolve_rental_price(
    db: Database, contract_id: int, item_id: int, on_date: str, quantity: int
) -> PriceQuote:
    """One-off resolution for a single delivery; see module docstring."""
    return PricingResolver.from_db(db).resolve(
        contract_id, item_id, parse_date(on_date, "delivery date"), quantity
    )
