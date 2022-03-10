"""Seeded property and fuzz tests.

Deterministic seeds keep failures reproducible: the same inputs run on
every machine, and a failure names the seed that produced it. Properties
assert invariants (round-trips, exact sums, no tracebacks), never mere
shapes.
"""

from __future__ import annotations

import contextlib
import random
import string

import pytest

from conftest import Cli
from linenloop.errors import LinenloopError, ValidationError
from linenloop.money import format_cents, parse_cents, split_cents, tax_cents
from linenloop.validation import parse_date, parse_weekdays, require_code, require_email

SEED = 20261224


def test_money_round_trip_property() -> None:
    rng = random.Random(SEED)
    for _ in range(500):
        cents = rng.randint(-(10**12), 10**12)
        assert parse_cents(format_cents(cents)) == cents


def test_split_cents_always_sums_exactly() -> None:
    rng = random.Random(SEED + 1)
    for _ in range(300):
        total = rng.randint(-100_000, 100_000)
        parts = rng.randint(1, 50)
        shares = split_cents(total, parts)
        assert len(shares) == parts
        assert sum(shares) == total
        assert max(shares) - min(shares) <= 1


def test_tax_is_monotonic_and_bounded() -> None:
    rng = random.Random(SEED + 2)
    for _ in range(300):
        subtotal = rng.randint(0, 10**9)
        rate = rng.randint(0, 10_000)
        tax = tax_cents(subtotal, rate)
        assert 0 <= tax <= subtotal
        assert tax_cents(subtotal + 100, rate) >= tax


def test_parse_cents_refuses_fractional_and_garbage() -> None:
    rng = random.Random(SEED + 3)
    alphabet = string.ascii_letters + string.punctuation + " "
    for _ in range(300):
        garbage = "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 12)))
        with contextlib.suppress(ValidationError):
            parse_cents(garbage)
        # A few strings like "1e3" or "+.5" are legitimately parseable;
        # what matters is no other exception type escapes.
    for fractional in ("1.005", "0.001", "10.999", "-3.14159"):
        with pytest.raises(ValidationError):
            parse_cents(fractional)


def test_validators_only_raise_typed_errors() -> None:
    rng = random.Random(SEED + 4)
    alphabet = string.printable
    validators = [
        lambda text: parse_date(text),
        lambda text: parse_weekdays(text),
        lambda text: require_code(text),
        lambda text: require_email(text),
    ]
    for _ in range(400):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 20)))
        for validate in validators:
            with contextlib.suppress(LinenloopError):
                validate(text)


def test_cli_fuzz_never_tracebacks(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    """Random argv from real tokens: exit codes stay in {0,1,2}, no traceback."""
    rng = random.Random(SEED + 5)
    tokens = [
        "customer",
        "item",
        "contract",
        "stock",
        "delivery",
        "wash",
        "invoice",
        "report",
        "site",
        "contact",
        "charge",
        "rate-card",
        "vehicle",
        "route",
        "add",
        "list",
        "show",
        "plan",
        "complete",
        "generate",
        "doctor",
        "health",
        "init",
        "--code",
        "X1",
        "--name",
        "Test",
        "--kind",
        "hotel",
        "--quantity",
        "3",
        "--quantity",
        "-1",
        "--quantity",
        "abc",
        "HTL-01",
        "SHT-Q",
        "2027-02-01",
        "--json",
        "--actor",
        "sam",
        "--limit",
        "0",
        "--limit",
        "999999",
        "",
        "..",
        "'; DROP TABLE--",
    ]
    for _ in range(250):
        argv = [rng.choice(tokens) for _ in range(rng.randint(1, 6))]
        try:
            status = cli(*argv, actor=None)
        except SystemExit as exc:  # argparse refuses malformed input itself
            assert exc.code in (0, 2)
        else:
            assert status in (0, 1, 2)
        captured = capsys.readouterr()
        assert "Traceback" not in captured.err
        assert "Traceback" not in captured.out


def test_cli_money_fuzz(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    rng = random.Random(SEED + 6)
    cli.add_customer()
    for _ in range(60):
        amount = "".join(rng.choice("0123456789.-+eE, ") for _ in range(rng.randint(1, 10)))
        try:
            status = cli(
                "item",
                "add",
                "--code",
                f"I{rng.randint(0, 10**9)}",
                "--name",
                "X",
                "--category",
                "sheet",
                "--rental",
                amount,
                "--replacement",
                "1.00",
            )
        except SystemExit as exc:  # amounts like "-3" read as options to argparse
            assert exc.code == 2
        else:
            assert status in (0, 2)
        assert "Traceback" not in capsys.readouterr().err
