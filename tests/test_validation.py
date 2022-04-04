import pytest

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
