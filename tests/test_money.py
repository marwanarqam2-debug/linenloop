import pytest

from linenloop.errors import ValidationError
from linenloop.money import format_cents, parse_cents, split_cents, tax_cents


def test_parse_and_format_round_trip() -> None:
    assert parse_cents("1.85") == 185
    assert parse_cents("24") == 2400
    assert parse_cents("-0.05") == -5
    assert format_cents(185) == "1.85"
    assert format_cents(-5) == "-0.05"
    assert format_cents(0) == "0.00"


@pytest.mark.parametrize("bad", ["", "abc", "1.005", "1,000.00", "NaN", "inf"])
def test_parse_refuses_bad_amounts(bad: str) -> None:
    with pytest.raises(ValidationError):
        parse_cents(bad)


def test_tax_rounds_half_up_once() -> None:
    assert tax_cents(10000, 2000) == 2000
    assert tax_cents(333, 1000) == 33
    assert tax_cents(335, 1000) == 34
    assert tax_cents(-335, 1000) == -34


def test_split_sums_exactly() -> None:
    assert split_cents(100, 3) == [34, 33, 33]
    assert sum(split_cents(10001, 7)) == 10001
    with pytest.raises(ValidationError):
        split_cents(100, 0)
