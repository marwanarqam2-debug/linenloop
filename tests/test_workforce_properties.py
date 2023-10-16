"""Seeded property tests: fairness and optimisation invariants.

Random inputs, fixed seeds: the award ranking is a deterministic
permutation honouring its policy, and cheapest cover never exceeds
capacity, never underfills while capacity remains, and never costs
more than any single-person cover. Money arithmetic is exact.
"""

from __future__ import annotations

import random
from datetime import date

import pytest

from linenloop.errors import ValidationError
from linenloop.workforce_common import (
    BidCandidate,
    CoverCandidate,
    allocate_cheapest_cover,
    bid_sort_key,
    bps_of,
    contract_minutes,
    cover_cost_cents,
    gini_bps,
    labour_cents,
    premium_cents,
    rank_bidders,
    seniority_days,
)

SEEDS = (1, 7, 42, 2027)


def _bidders(rng: random.Random, count: int) -> list[BidCandidate]:
    return [
        BidCandidate(f"S-{index:02d}", rng.randint(1, 5), rng.randint(0, 9000), rng.randint(0, 6))
        for index in range(count)
    ]


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("policy", ["fairness", "seniority", "preference"])
def test_ranking_is_deterministic_permutation(seed: int, policy: str) -> None:
    bidders = _bidders(random.Random(seed), 25)
    ranked = rank_bidders(bidders, policy)
    assert sorted(c.staff_code for c in ranked) == [c.staff_code for c in bidders]
    # Input order must not matter: shuffled input, identical output.
    shuffled = list(bidders)
    random.Random(seed + 1).shuffle(shuffled)
    assert rank_bidders(shuffled, policy) == ranked
    keys = [bid_sort_key(candidate, policy) for candidate in ranked]
    assert keys == sorted(keys)


@pytest.mark.parametrize("seed", SEEDS)
def test_fairness_never_prefers_more_recent_awards(seed: int) -> None:
    ranked = rank_bidders(_bidders(random.Random(seed), 30), "fairness")
    recent = [candidate.recent_awards for candidate in ranked]
    assert recent == sorted(recent)


def test_ranking_tie_breaks_on_code() -> None:
    tied = [BidCandidate("S-B", 1, 100, 0), BidCandidate("S-A", 1, 100, 0)]
    for policy in ("fairness", "seniority", "preference"):
        assert [c.staff_code for c in rank_bidders(tied, policy)] == ["S-A", "S-B"]
    with pytest.raises(ValidationError, match="bid twice"):
        rank_bidders([tied[0], tied[0]], "fairness")


def _candidates(rng: random.Random, count: int) -> list[CoverCandidate]:
    return [
        CoverCandidate(
            f"S-{index:02d}",
            rng.choice((900, 1200, 1600, 2000, 2600)),
            rng.randint(0, 2400),
            rng.randint(0, 900),
        )
        for index in range(count)
    ]


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("premium_bps", [0, 2500, 5000, 10000])
def test_cover_respects_capacity_and_fills(seed: int, premium_bps: int) -> None:
    candidates = _candidates(random.Random(seed), 12)
    capacity = sum(c.straight_minutes + c.overtime_capacity for c in candidates)
    for needed in (0, 1, 600, 5000, capacity, capacity + 500):
        allocated, unfilled = allocate_cheapest_cover(candidates, needed, premium_bps)
        bought = sum(minutes for minutes, _ in allocated.values())
        assert bought + unfilled == needed
        assert unfilled == max(0, needed - capacity)
        by_code = {c.staff_code: c for c in candidates}
        for code, (minutes, overtime) in allocated.items():
            person = by_code[code]
            assert minutes <= person.straight_minutes + person.overtime_capacity
            assert overtime <= person.overtime_capacity
            # Overtime is bought only once straight time is exhausted
            # for that person, unless another tier was cheaper -- the
            # segment order guarantees overtime taken implies the
            # person's straight segment was taken or dearer.
            assert overtime == 0 or minutes > person.straight_minutes or premium_bps == 0


@pytest.mark.parametrize("seed", SEEDS)
def test_cover_is_cheapest_against_brute_force_small(seed: int) -> None:
    # Brute force over whole-segment choices for three people with
    # small capacities, in 60-minute units, proves optimality.
    rng = random.Random(seed)
    candidates = [
        CoverCandidate(
            f"S-{i}",
            rng.choice((1000, 1500, 2000)),
            rng.choice((0, 60, 120)),
            rng.choice((0, 60, 120)),
        )
        for i in range(3)
    ]
    premium_bps = 5000
    needed = 180
    allocated, unfilled = allocate_cheapest_cover(candidates, needed, premium_bps)
    rates = {c.staff_code: c.hourly_rate_cents for c in candidates}
    best = None
    for a in range(0, 241, 60):
        for b in range(0, 241, 60):
            for c_minutes in range(0, 241, 60):
                picks = dict(zip(("S-0", "S-1", "S-2"), (a, b, c_minutes), strict=True))
                if sum(picks.values()) < needed:
                    continue
                cost = 0
                feasible = True
                for person in candidates:
                    minutes = picks[person.staff_code]
                    if minutes > person.straight_minutes + person.overtime_capacity:
                        feasible = False
                        break
                    overtime = max(0, minutes - person.straight_minutes)
                    cost += cover_cost_cents(
                        minutes, overtime, person.hourly_rate_cents, premium_bps
                    )[2]
                if feasible and (best is None or cost < best):
                    best = cost
    bought_cost = sum(
        cover_cost_cents(m, o, rates[code], premium_bps)[2] for code, (m, o) in allocated.items()
    )
    capacity = sum(c.straight_minutes + c.overtime_capacity for c in candidates)
    if capacity >= needed:
        assert unfilled == 0 and best is not None and bought_cost <= best


def test_cover_deterministic_ties() -> None:
    twins = [CoverCandidate("S-B", 1500, 600, 0), CoverCandidate("S-A", 1500, 600, 0)]
    allocated, unfilled = allocate_cheapest_cover(twins, 600, 5000)
    assert allocated == {"S-A": (600, 0)} and unfilled == 0
    with pytest.raises(ValidationError, match="repeat"):
        allocate_cheapest_cover([twins[0], twins[0]], 60, 5000)


@pytest.mark.parametrize(
    "minutes,rate,expected",
    [
        (60, 2000, 2000),
        (450, 2000, 15000),
        (1, 1000, 17),
        (3, 1000, 50),
        (0, 2000, 0),
    ],
)
def test_labour_cents_half_up(minutes: int, rate: int, expected: int) -> None:
    assert labour_cents(minutes, rate) == expected


def test_premium_and_cover_cost() -> None:
    assert premium_cents(300, 2000, 5000) == 5000
    assert premium_cents(300, 2000, 0) == 0
    assert cover_cost_cents(2700, 300, 2000, 5000) == (90000, 5000, 95000)
    with pytest.raises(ValidationError, match="exceed"):
        cover_cost_cents(100, 200, 2000, 5000)


def test_contract_seniority_bps_gini() -> None:
    assert contract_minutes(2400, date(2027, 3, 1), date(2027, 3, 7)) == 2400
    assert contract_minutes(2400, date(2027, 3, 1), date(2027, 3, 14)) == 4800
    assert contract_minutes(2400, date(2027, 3, 1), date(2027, 3, 3)) == 1028
    assert seniority_days("2020-01-01", date(2027, 1, 1)) == 2557
    assert seniority_days(None, date(2027, 1, 1)) == 0
    assert seniority_days("2030-01-01", date(2027, 1, 1)) == 0
    assert bps_of(1, 3) == 3333 and bps_of(5, 0) == 0
    assert gini_bps([]) == 0 and gini_bps([2, 2, 2]) == 0
    assert gini_bps([0, 0, 0, 4]) == 7500
    assert gini_bps([1, 3]) == 2500
