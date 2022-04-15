"""Recurring generation: dates, conflicts, top-up arithmetic."""

from __future__ import annotations

from datetime import date

import pytest

from linenloop.errors import ValidationError
from linenloop.recurring import (
    ContractTerms,
    contract_dates,
    delivery_code,
    plan_generation,
    plan_many,
    top_up_lines,
)

MONDAY = date(2027, 2, 1)


def terms(**kwargs: object) -> ContractTerms:
    base: dict[str, object] = {
        "code": "C-1",
        "weekdays": (0, 3),  # Mon, Thu
        "starts_on": date(2027, 1, 1),
        "ends_on": None,
        "status": "active",
        "par_levels": {"SHT-Q": 100, "TWL-B": 50},
    }
    base.update(kwargs)
    return ContractTerms(**base)  # type: ignore[arg-type]


def test_contract_dates_follow_weekdays() -> None:
    dates = contract_dates(terms(), MONDAY, date(2027, 2, 14))
    assert dates == [date(2027, 2, 1), date(2027, 2, 4), date(2027, 2, 8), date(2027, 2, 11)]
    assert delivery_code("C-1", MONDAY) == "C-1-20270201"
    with pytest.raises(ValidationError, match="366"):
        contract_dates(terms(), MONDAY, date(2028, 3, 1))
    with pytest.raises(ValidationError, match="weekday"):
        contract_dates(terms(weekdays=(9,)), MONDAY, date(2027, 2, 7))


def test_top_up_lines_deliver_shortfall_and_collect() -> None:
    lines = top_up_lines({"SHT-Q": 100, "TWL-B": 50}, {"SHT-Q": 70, "TWL-B": 50})
    assert [(line.item_code, line.kind, line.quantity) for line in lines] == [
        ("SHT-Q", "deliver", 30),
        ("SHT-Q", "collect", 70),
        ("TWL-B", "collect", 50),
    ]
    # Nothing on site: deliver full par, collect par of soiled expected.
    empty = top_up_lines({"SHT-Q": 100}, {})
    assert [(line.kind, line.quantity) for line in empty] == [("deliver", 100), ("collect", 100)]
    # Over par: no deliver line, collect capped at par.
    over = top_up_lines({"SHT-Q": 100}, {"SHT-Q": 140})
    assert [(line.kind, line.quantity) for line in over] == [("collect", 100)]
    assert top_up_lines({"SHT-Q": 0}, {}) == ()


def test_generation_skips_conflicts_with_reasons() -> None:
    plan = plan_generation(
        terms(ends_on=date(2027, 2, 8)),
        MONDAY,
        date(2027, 2, 14),
        existing_dates={date(2027, 2, 4)},
        on_site={"SHT-Q": 100, "TWL-B": 20},
    )
    assert [d.scheduled_on for d in plan.deliveries] == [date(2027, 2, 1), date(2027, 2, 8)]
    reasons = {s.scheduled_on: s.reason for s in plan.skipped}
    assert reasons[date(2027, 2, 4)] == "delivery already exists that day"
    assert reasons[date(2027, 2, 11)] == "after contract end"
    first = plan.deliveries[0]
    assert first.code == "C-1-20270201"
    assert ("TWL-B", "deliver", 30) in [
        (line.item_code, line.kind, line.quantity) for line in first.lines
    ]


def test_paused_contract_generates_nothing_but_says_why() -> None:
    plan = plan_generation(terms(status="paused"), MONDAY, date(2027, 2, 7))
    assert plan.deliveries == ()
    assert {s.reason for s in plan.skipped} == {"contract is paused"}


def test_plan_many_sorts_and_merges() -> None:
    other = terms(code="C-2", weekdays=(1,), par_levels={"SHT-Q": 10})
    plan = plan_many([terms(), other], MONDAY, date(2027, 2, 7))
    assert [d.code for d in plan.deliveries] == [
        "C-1-20270201",
        "C-2-20270202",
        "C-1-20270204",
    ]
    assert plan.total_pieces > 0
