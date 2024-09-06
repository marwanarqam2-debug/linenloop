"""Shared seeding for the franchise tests, in one place.

Everything seeds through domain creators -- franchisees, agreements,
existing plants/territories, grants, assignments, statements -- so
the states under test are the ones production code produces. The
standard agreement: 2027-2029, 6% royalty + 2% marketing on
net-of-tax-refunds, $500 monthly minimum. The standard January 2027
statement declares $10,000 gross, $800 tax, $200 refunds, $100
discounts: base $9,000, royalty $540, marketing $180, total $720.
"""

from __future__ import annotations

from linenloop import franchise_agreements as agreements
from linenloop import franchise_grants as grants
from linenloop import franchise_royalties as royalties
from linenloop import franchisees
from linenloop.db import Database, Row
from linenloop.plants import add_plant
from linenloop.territories import add_territory

ACTOR = "sam"


def franchisee(db: Database, code: str = "FR-1", *, activate: bool = True) -> Row:
    row = franchisees.add_franchisee(
        db,
        ACTOR,
        code,
        f"{code} Laundry",
        f"{code} Laundry Ltd",
        "company",
        f"{code.lower()}@example.com",
        f"REG-{code}",
    )
    if activate:
        row = franchisees.set_franchisee_status(db, ACTOR, code, "active")
    return row


def agreement(
    db: Database,
    code: str = "AGR-1",
    franchisee_code: str = "FR-1",
    *,
    activate: bool = True,
    **overrides: object,
) -> Row:
    terms: dict[str, object] = {
        "starts_on": "2027-01-01",
        "ends_on": "2029-12-31",
        "royalty_bps": 600,
        "marketing_bps": 200,
        "minimum_royalty_cents": 50000,
        "revenue_base": "net_of_tax_refunds",
        "initial_fee_cents": 100000,
        "renewal_term_months": 36,
        "notice_days": 90,
        "cure_days": 30,
        "transfer_fee_bps": 200,
    }
    terms.update(overrides)
    row = agreements.add_agreement(db, ACTOR, code, franchisee_code, **terms)  # type: ignore[arg-type]
    if activate:
        row = agreements.activate_agreement(db, ACTOR, code, "2026-12-15")
    return row


def territory(db: Database, code: str = "TER-1") -> Row:
    return add_territory(db, ACTOR, code, f"Territory {code}")


def plant(db: Database, code: str = "PL-1") -> Row:
    return add_plant(db, ACTOR, code, f"Plant {code}")


def grant(
    db: Database,
    code: str = "GR-1",
    agreement_code: str = "AGR-1",
    territory_code: str = "TER-1",
    exclusivity: str = "exclusive",
    starts_on: str = "2027-01-01",
    ends_on: str = "2029-12-31",
) -> Row:
    return grants.add_grant(
        db, ACTOR, code, agreement_code, territory_code, exclusivity, starts_on, ends_on
    )


def assignment(
    db: Database,
    code: str = "AS-1",
    agreement_code: str = "AGR-1",
    plant_code: str = "PL-1",
    starts_on: str = "2027-01-01",
    ends_on: str = "2029-12-31",
) -> Row:
    return grants.assign_plant(db, ACTOR, code, agreement_code, plant_code, starts_on, ends_on)


def statement(
    db: Database,
    code: str = "ST-2027-01",
    agreement_code: str = "AGR-1",
    *,
    issue: bool = True,
    gross_cents: int = 1000000,
    period_start: str = "2027-01-01",
    period_end: str = "2027-01-31",
    issued_on: str = "2027-02-05",
    due_on: str = "2027-02-20",
) -> Row:
    row = royalties.add_statement(
        db,
        ACTOR,
        code,
        agreement_code,
        period_start,
        period_end,
        gross_cents,
        80000,
        20000,
        10000,
        f"POS-{code}",
    )
    if issue:
        row = royalties.issue_statement(db, ACTOR, code, issued_on, due_on)
    return row


def operating_franchise(db: Database) -> dict[str, Row]:
    """FR-1 + AGR-1 active, exclusive TER-1 grant, PL-1 assignment."""
    return {
        "franchisee": franchisee(db),
        "agreement": agreement(db),
        "territory": territory(db),
        "plant": plant(db),
        "grant": grant(db),
        "assignment": assignment(db),
    }


def network(
    db: Database,
    grosses: tuple[int, ...] = (1000000, 800000, 600000, 400000),
) -> list[str]:
    """One active agreement + issued Jan statement per gross figure."""
    codes = []
    for index, gross in enumerate(grosses, start=1):
        franchisee(db, f"FR-{index}")
        agreement(db, f"AGR-{index}", f"FR-{index}")
        statement(db, f"ST-{index}", f"AGR-{index}", gross_cents=gross)
        codes.append(f"AGR-{index}")
    return codes
