"""Exact integer arithmetic: one rounding rule for every domain."""

from __future__ import annotations

import pytest

from linenloop import arithmetic
from linenloop.energy_common import bps_of as energy_bps_of
from linenloop.errors import ValidationError
from linenloop.production_common import bps_of as production_bps_of
from linenloop.production_common import div_round as production_div_round
from linenloop.tenders_common import bps_of as tenders_bps_of
from linenloop.textile_common import share_bps as textile_share_bps
from linenloop.workforce_common import div_round as workforce_div_round
from linenloop.workforce_common import share_bps as workforce_share_bps


@pytest.mark.parametrize(
    ("numerator", "denominator", "expected"),
    [(5, 2, 3), (3, 2, 2), (4, 2, 2), (1, 3, 0), (2, 3, 1), (-5, 2, -3), (-1, 3, 0)],
)
def test_round_div_half_away_from_zero(numerator: int, denominator: int, expected: int) -> None:
    assert arithmetic.round_div(numerator, denominator) == expected


def test_round_div_refuses_non_positive_divisor() -> None:
    with pytest.raises(ValidationError):
        arithmetic.round_div(1, 0)


def test_div_round_names_the_domain_in_its_refusal() -> None:
    with pytest.raises(ValidationError, match="production arithmetic is non-negative"):
        production_div_round(-1, 2)
    with pytest.raises(ValidationError, match="workforce arithmetic is non-negative"):
        workforce_div_round(-1, 2)
    assert production_div_round(5, 2) == workforce_div_round(5, 2) == 3


@pytest.mark.parametrize(
    ("part", "whole", "expected"),
    [(1, 4, 2500), (1, 3, 3333), (2, 3, 6667), (5, 0, 0), (-120, 400, -3000)],
)
def test_ratio_bps(part: int, whole: int, expected: int) -> None:
    assert arithmetic.ratio_bps(part, whole) == expected
    assert production_bps_of(part, whole) == expected
    assert textile_share_bps(part, whole) == expected
    assert workforce_share_bps(part, whole) == expected


def test_bps_amount_signed() -> None:
    assert arithmetic.bps_amount(10001, 2500) == 2500
    assert arithmetic.bps_amount(-10001, 2500) == -2500
    assert energy_bps_of(10001, 2500) == tenders_bps_of(10001, 2500) == 2500


def test_ceil_div_and_require_bps() -> None:
    assert arithmetic.ceil_div(7, 2) == 4
    assert arithmetic.ceil_div(-7, 2) == -3
    assert arithmetic.require_bps(10000, "rate") == 10000
    with pytest.raises(ValidationError):
        arithmetic.require_bps(10001, "rate")


def test_round_fraction_half_away_from_zero() -> None:
    from fractions import Fraction

    from linenloop.arithmetic import round_fraction

    assert round_fraction(Fraction(5, 2)) == 3
    assert round_fraction(Fraction(-5, 2)) == -3
    assert round_fraction(Fraction(7, 3)) == 2
    assert round_fraction(Fraction(0, 1)) == 0
