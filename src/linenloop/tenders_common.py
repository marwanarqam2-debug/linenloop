"""Shared arithmetic and plumbing for the commercial-depth modules.

Three decisions live here once so tenders, guardrails, variations,
price experiments and ABC cannot drift apart:

* percentages that gate money are integer basis points, rounded
  half-up (away from zero for negatives) exactly once;
* a price built to hit a target margin is rounded *up* to the cent,
  because rounding down would silently miss the margin promised;
* allocating a pool across driver quantities uses largest-remainder
  apportionment, so allocated cents sum to the pool total exactly --
  never a cent created, never a cent lost to rounding.

Coded-entity plumbing reuses :mod:`linenloop.records`; wiring this
round adds the new coded tables to that module's allowlist.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.customers import get_customer
from linenloop.db import Database, Row
from linenloop.errors import ConflictError, NotFoundError, ValidationError
from linenloop.records import ensure_new_code, fetch_by_code

ROLES = ("rep", "manager", "director", "finance")
ROLE_RANK = {role: rank for rank, role in enumerate(ROLES)}


def require_role(role: str, field: str = "role") -> str:
    return v.require_choice(role, ROLES, field)


def role_at_least(role: str, minimum: str) -> bool:
    """True when ``role`` carries at least ``minimum`` authority."""
    return ROLE_RANK[require_role(role)] >= ROLE_RANK[require_role(minimum, "minimum role")]


def bps_of(amount_cents: int, bps: int) -> int:
    """``bps`` basis points of an amount, half-up away from zero."""
    numerator = amount_cents * bps
    if numerator >= 0:
        return (numerator + 5000) // 10000
    return -((-numerator + 5000) // 10000)


def margin_bps(revenue_cents: int, cost_cents: int) -> int:
    """Gross margin in basis points of revenue; revenue must be positive.

    Floor division, deliberately: a margin reported for approval must
    never be flattered by rounding, so 19.999% reads as 1999 bps and
    falls in the band below, not the one above.
    """
    if revenue_cents <= 0:
        raise ValidationError(f"revenue must be positive to state a margin: {revenue_cents}")
    return (revenue_cents - cost_cents) * 10000 // revenue_cents


def price_for_margin(cost_cents: int, target_margin_bps: int) -> int:
    """Smallest price whose margin is at least ``target_margin_bps``."""
    v.require_int(cost_cents, "cost cents", minimum=0)
    v.require_int(target_margin_bps, "target margin basis points", -9999, 9999)
    denominator = 10000 - target_margin_bps
    return -(-cost_cents * 10000 // denominator)  # ceil for non-negative cost


def discount_bps(list_cents: int, offered_cents: int) -> int:
    """Discount off list in bps; a premium reads as a negative discount."""
    if list_cents <= 0:
        raise ValidationError(f"list price must be positive: {list_cents}")
    return (list_cents - offered_cents) * 10000 // list_cents


def allocate_exact(total_cents: int, quantities: list[tuple[str, int]]) -> dict[str, int]:
    """Split ``total_cents`` pro-rata to quantities, summing exactly.

    Largest-remainder apportionment: every subject gets the floor of
    its exact share, then the leftover cents go one each to the
    largest fractional remainders, ties broken by subject key so the
    result is deterministic and re-runnable. Negative totals (a credit
    pool) allocate by the same rule on the absolute value and negate,
    which keeps the exact-sum invariant for either sign.
    """
    if not quantities:
        raise ValidationError("allocation needs at least one subject")
    keys = [key for key, _ in quantities]
    if len(set(keys)) != len(keys):
        raise ValidationError("allocation subjects must be distinct")
    for key, quantity in quantities:
        v.require_int(quantity, f"driver quantity for {key}", minimum=0)
    driver_total = sum(quantity for _, quantity in quantities)
    if driver_total <= 0:
        raise ValidationError("driver quantities sum to zero; nothing to allocate against")
    sign = -1 if total_cents < 0 else 1
    pool = abs(total_cents)
    shares: dict[str, int] = {}
    remainders: list[tuple[int, str]] = []
    for key, quantity in quantities:
        exact_numerator = pool * quantity
        shares[key] = exact_numerator // driver_total
        remainders.append((exact_numerator % driver_total, key))
    leftover = pool - sum(shares.values())
    # Largest remainder first; key order breaks ties deterministically.
    for _, key in sorted(remainders, key=lambda pair: (-pair[0], pair[1]))[:leftover]:
        shares[key] += 1
    return {key: sign * cents for key, cents in shares.items()}


def parse_pairs(text: str, field: str) -> list[tuple[str, int]]:
    """Parse ``KEY=integer,KEY=integer``; duplicates fail loudly."""
    pairs: list[tuple[str, int]] = []
    seen: set[str] = set()
    for part in text.split(","):
        token = part.strip()
        if not token:
            continue
        key, separator, raw = token.partition("=")
        key = key.strip()
        if not separator or not key:
            raise ValidationError(f"{field} entries look like KEY=number: {part!r}")
        if key in seen:
            raise ValidationError(f"{field} names {key} twice")
        seen.add(key)
        try:
            pairs.append((key, int(raw.strip())))
        except ValueError:
            raise ValidationError(f"{field} value is not a whole number: {part!r}") from None
    if not pairs:
        raise ValidationError(f"{field} must name at least one entry")
    return pairs


def new_coded(db: Database, table: str, code: str, label: str, field: str) -> str:
    """Validate a code and refuse it if the table already carries it."""
    cleaned = v.require_code(code, field)
    ensure_new_code(db, table, cleaned, label)
    return cleaned


def fetch_coded(db: Database, sql: str, code: str, label: str, field: str) -> Row:
    return fetch_by_code(db, sql, code, label, field)


def require_distinct_person(actor: str, other: str, what: str) -> None:
    """Second-person rule: the decider is never the requester."""
    if actor.strip().lower() == other.strip().lower():
        raise ConflictError(f"{what} needs a second person; {actor} requested it")


def optional_customer_id(db: Database, customer_code: str | None) -> int | None:
    if not customer_code:
        return None
    return int(get_customer(db, customer_code)["id"])


def subject_key(subject_kind: str, customer_code: str, contract_code: str) -> str:
    """Stable allocation key: ``customer:HTL-01`` or ``contract:C-1``."""
    return f"{subject_kind}:{customer_code if subject_kind == 'customer' else contract_code}"


def check_period(period_start: str, period_end: str) -> tuple[str, str]:
    start, end = v.parse_period(period_start, period_end)
    return start.isoformat(), end.isoformat()


def not_found(label: str, code: str) -> NotFoundError:
    return NotFoundError(f"no such {label}: {code}")
