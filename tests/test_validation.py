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
