import pytest

from linenloop import validation
from linenloop.errors import ValidationError
from linenloop.validation import format_weekdays, parse_date, parse_weekdays, require_code


def test_codes() -> None:
    assert require_code("HTL-01") == "HTL-01"
    for bad in ["", "-x", "has space", "a/b"]:
        with pytest.raises(ValidationError):
            require_code(bad)


def test_weekdays() -> None:
    assert parse_weekdays("fri,mon,wed") == (0, 2, 4)
    assert parse_weekdays("0,2,4") == (0, 2, 4)
    assert format_weekdays((0, 2, 4)) == "mon,wed,fri"
    with pytest.raises(ValidationError):
        parse_weekdays("funday")


def test_dates() -> None:
    assert parse_date("2026-12-24").isoformat() == "2026-12-24"
    with pytest.raises(ValidationError):
        parse_date("24/12/2026")


def test_time_and_coordinate_validation() -> None:
    from linenloop.validation import require_coordinate, require_time

    assert require_time("06:30") == "06:30"
    for bad in ("6:30", "24:00", "12:60", "noon", ""):
        with pytest.raises(ValidationError):
            require_time(bad)
    assert require_coordinate(-0.12, "longitude", -180.0, 180.0) == -0.12
    with pytest.raises(ValidationError):
        require_coordinate(float("inf"), "latitude", -90.0, 90.0)


def test_text_and_choice_validation() -> None:
    from linenloop.validation import optional_text, require_choice, require_email, require_text

    assert require_text("  Harbour  ", "name") == "Harbour"
    with pytest.raises(ValidationError):
        require_text("   ", "name")
    with pytest.raises(ValidationError):
        require_text("x" * 201, "name")
    assert optional_text(None, "note") == ""
    assert require_choice("HOTEL", ("hotel", "spa"), "kind") == "hotel"
    with pytest.raises(ValidationError):
        require_choice("castle", ("hotel", "spa"), "kind")
    assert require_email("") == ""
    with pytest.raises(ValidationError):
        require_email("jo@example")


def test_require_strict_int_refuses_bool_and_float() -> None:
    assert validation.require_strict_int(3, "count", 0, 10) == 3
    for bad in (True, 1.5, "3"):
        with pytest.raises(ValidationError):
            validation.require_strict_int(bad, "count", 0, 10)  # type: ignore[arg-type]


def test_require_cents_amount_bounds() -> None:
    assert validation.require_cents_amount(-5, "amount") == -5
    with pytest.raises(ValidationError):
        validation.require_cents_amount(1.5, "amount")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        validation.require_cents_amount(10**15, "amount", ledger_bound=10**12)


def test_cents_checker_binds_bound_and_default() -> None:
    from linenloop.validation import cents_checker

    check = cents_checker(1000, 0)
    assert check(500, "amount", None) == 500
    with pytest.raises(ValidationError):
        check(-1, "amount", 0)
    with pytest.raises(ValidationError):
        check(1001, "amount", 0)
    unbounded = cents_checker(None)
    assert unbounded(-5, "amount", None) == -5


def test_count_checker_binds_bounds_and_noun() -> None:
    from linenloop.validation import count_checker

    check = count_checker(0, 10)
    assert check(3, "pieces") == 3
    with pytest.raises(ValidationError):
        check(3, "pieces", 0, 2)
    with pytest.raises(ValidationError):
        check(11, "pieces")
    with pytest.raises(ValidationError):
        check(True, "pieces")  # type: ignore[arg-type]
