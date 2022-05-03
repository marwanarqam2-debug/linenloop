"""Recurring delivery generation: pure planning, no persistence.

A contract promises deliveries on named weekdays between its start and
end. Turning that promise into concrete planned deliveries for a window
is a derivation with three honest outcomes per date: generate, skip
because a delivery already exists that day, or skip because the date is
outside the contract's life. Quantities top the customer site up to par
given what is already on site, and collect the same par quantity of
soiled stock unless told otherwise.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from linenloop.errors import ValidationError


@dataclass(frozen=True)
class ContractTerms:
    code: str
    weekdays: tuple[int, ...]  # 0=Mon .. 6=Sun
    starts_on: date
    ends_on: date | None
    status: str
    par_levels: dict[str, int]  # item code -> par


@dataclass(frozen=True)
class PlannedLine:
    item_code: str
    kind: str  # deliver | collect
    quantity: int


@dataclass(frozen=True)
class PlannedDelivery:
    code: str
    contract_code: str
    scheduled_on: date
    lines: tuple[PlannedLine, ...]


@dataclass(frozen=True)
class SkippedDate:
    contract_code: str
    scheduled_on: date
    reason: str


@dataclass(frozen=True)
class GenerationPlan:
    deliveries: tuple[PlannedDelivery, ...]
    skipped: tuple[SkippedDate, ...]

    @property
    def total_pieces(self) -> int:
        return sum(line.quantity for delivery in self.deliveries for line in delivery.lines)


def delivery_code(contract_code: str, day: date) -> str:
    """Deterministic code, so regeneration collides instead of duplicating."""
    return f"{contract_code}-{day.strftime('%Y%m%d')}"


def contract_dates(terms: ContractTerms, start: date, end: date) -> list[date]:
    if end < start:
        raise ValidationError("generation window must end on or after it starts")
    if (end - start).days > 366:
        raise ValidationError("generation window is at most 366 days")
    if not terms.weekdays:
        raise ValidationError(f"contract {terms.code} has no delivery weekdays")
    for weekday in terms.weekdays:
        if not 0 <= weekday <= 6:
            raise ValidationError(f"weekday out of range: {weekday}")
    dates: list[date] = []
    cursor = start
    while cursor <= end:
        if cursor.weekday() in terms.weekdays:
            dates.append(cursor)
        cursor += timedelta(days=1)
    return dates


def top_up_lines(
    par_levels: dict[str, int],
    on_site: dict[str, int],
    *,
    collect_par: bool = True,
) -> tuple[PlannedLine, ...]:
    """Deliver the shortfall to par; collect par (or on-site if less).

    Items already at or above par get no deliver line -- sending clean
    stock a site cannot store is how par levels stop meaning anything.
    Unknown on-site items are ignored here because the contract, not the
    stocktake, defines what this delivery is for.
    """
    lines: list[PlannedLine] = []
    for item_code in sorted(par_levels):
        par = par_levels[item_code]
        if par < 0:
            raise ValidationError(f"par level for {item_code} must not be negative")
        if par == 0:
            continue
        have = on_site.get(item_code, 0)
        if have < 0:
            raise ValidationError(f"on-site quantity for {item_code} must not be negative")
        shortfall = par - have
        if shortfall > 0:
            lines.append(PlannedLine(item_code, "deliver", shortfall))
        if collect_par:
            collect = min(par, have) if have else par
            if collect > 0:
                lines.append(PlannedLine(item_code, "collect", collect))
    return tuple(lines)


def plan_generation(
    terms: ContractTerms,
    start: date,
    end: date,
    *,
    existing_dates: set[date] | None = None,
    existing_codes: set[str] | None = None,
    on_site: dict[str, int] | None = None,
    collect_par: bool = True,
) -> GenerationPlan:
    """Plan deliveries for one contract over a window, conflicts named."""
    existing_dates = existing_dates or set()
    existing_codes = existing_codes or set()
    deliveries: list[PlannedDelivery] = []
    skipped: list[SkippedDate] = []
    for day in contract_dates(terms, start, end):
        if terms.status != "active":
            skipped.append(SkippedDate(terms.code, day, f"contract is {terms.status}"))
            continue
        if day < terms.starts_on:
            skipped.append(SkippedDate(terms.code, day, "before contract start"))
            continue
        if terms.ends_on is not None and day > terms.ends_on:
            skipped.append(SkippedDate(terms.code, day, "after contract end"))
            continue
        code = delivery_code(terms.code, day)
        if day in existing_dates:
            skipped.append(SkippedDate(terms.code, day, "delivery already exists that day"))
            continue
        if code in existing_codes:
            skipped.append(SkippedDate(terms.code, day, f"delivery code {code} already used"))
            continue
        lines = top_up_lines(terms.par_levels, on_site or {}, collect_par=collect_par)
        deliveries.append(PlannedDelivery(code, terms.code, day, lines))
    return GenerationPlan(tuple(deliveries), tuple(skipped))


def plan_many(
    contracts: list[ContractTerms],
    start: date,
    end: date,
    *,
    existing: dict[str, set[date]] | None = None,
    existing_codes: set[str] | None = None,
    on_site_by_contract: dict[str, dict[str, int]] | None = None,
) -> GenerationPlan:
    """Plan for several contracts; deliveries sorted by date then code."""
    existing = existing or {}
    on_site_by_contract = on_site_by_contract or {}
    deliveries: list[PlannedDelivery] = []
    skipped: list[SkippedDate] = []
    for terms in contracts:
        plan = plan_generation(
            terms,
            start,
            end,
            existing_dates=existing.get(terms.code, set()),
            existing_codes=existing_codes,
            on_site=on_site_by_contract.get(terms.code, {}),
        )
        deliveries.extend(plan.deliveries)
        skipped.extend(plan.skipped)
    deliveries.sort(key=lambda d: (d.scheduled_on, d.code))
    skipped.sort(key=lambda s: (s.scheduled_on, s.contract_code))
    return GenerationPlan(tuple(deliveries), tuple(skipped))
