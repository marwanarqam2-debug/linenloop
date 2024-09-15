"""Countries, regions, plant assignments, commodity codes, tariffs."""

from __future__ import annotations

import sys

import pytest

from intl_seed import ACTOR, registry, tariffs
from linenloop import intl_countries, intl_tariffs
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_registry_round_trip(db: Database) -> None:
    registry(db)
    uk = intl_countries.get_country(db, "UK")
    assert uk["iso2"] == "GB"
    assert uk["currency_code"] == "GBP"
    assert uk["region_code"] == "EMEA"
    assert uk["timezone"] == "Europe/London"
    assert [c["code"] for c in intl_countries.list_countries(db, region_code="EMEA")] == [
        "EG",
        "UK",
    ]
    summary = intl_countries.country_summary(db, "UK")
    assert summary["assignments"] == 1
    assert summary["inbound_transfers"] == 0
    assignments = intl_countries.list_assignments(db, plant_code="NORTH")
    assert [(a["code"], a["country_code"], a["role"]) for a in assignments] == [
        ("ASG-NORTH", "UK", "primary")
    ]


def test_country_shape_validation(db: Database) -> None:
    intl_countries.add_region(db, ACTOR, "EMEA", "EMEA")
    bad = [
        # iso2, currency, language, timezone each refused for shape.
        ("UK", "United Kingdom", "EMEA", "GBR", "GBP", "en", "Europe/London"),
        ("UK", "United Kingdom", "EMEA", "GB", "GB", "en", "Europe/London"),
        ("UK", "United Kingdom", "EMEA", "GB", "GBP", "English", "Europe/London"),
        ("UK", "United Kingdom", "EMEA", "GB", "GBP", "en", "London/Europe"),
        ("UK", "United Kingdom", "EMEA", "GB", "GBP", "en", "GMT"),
    ]
    for args in bad:
        with pytest.raises(ValidationError) as caught:
            intl_countries.add_country(db, ACTOR, *args)
        assert caught.value.code == "validation"
        assert caught.value.exit_status == 2
    with pytest.raises(NotFoundError) as caught:
        intl_countries.add_country(
            db,
            ACTOR,
            "UK",
            "United Kingdom",
            "NOPE",
            "GB",
            "GBP",
            "en",
            "Europe/London",
        )
    assert caught.value.code == "not_found"


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_country_duplicate_code_and_iso2(db: Database) -> None:
    registry(db)
    with pytest.raises(ConflictError, match="already exists"):
        intl_countries.add_country(
            db, ACTOR, "UK", "Again", "EMEA", "FR", "EUR", "fr", "Europe/Paris"
        )
    with pytest.raises(ConflictError, match="iso2 GB already belongs"):
        intl_countries.add_country(
            db, ACTOR, "GB2", "Again", "EMEA", "GB", "GBP", "en", "Europe/London"
        )


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_assignment_overlap_and_roles(db: Database) -> None:
    registry(db)
    # Same plant, same role, overlapping range: refused even in
    # another country -- the plant cannot be primary in two places.
    with pytest.raises(ConflictError, match="already has a primary assignment"):
        intl_countries.add_assignment(
            db,
            ACTOR,
            "ASG-X",
            "NORTH",
            "EG",
            "primary",
            "Africa/Cairo",
            "2027-06-01",
        )
    # The overflow role is a different question and may coexist.
    overflow = intl_countries.add_assignment(
        db,
        ACTOR,
        "ASG-NORTH-EG",
        "NORTH",
        "EG",
        "overflow",
        "Africa/Cairo",
        "2027-06-01",
        "2027-12-31",
    )
    assert overflow["status"] == "active"
    with pytest.raises(ValidationError, match="assignment role"):
        intl_countries.add_assignment(
            db,
            ACTOR,
            "ASG-Y",
            "NORTH",
            "EG",
            "backup",
            "Africa/Cairo",
            "2028-01-01",
        )
    with pytest.raises(ValidationError, match="effective to"):
        intl_countries.add_assignment(
            db,
            ACTOR,
            "ASG-Z",
            "DELTA",
            "UK",
            "overflow",
            "Europe/London",
            "2027-06-01",
            "2027-05-31",
        )


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_assignment_end_then_successor(db: Database) -> None:
    registry(db)
    ended = intl_countries.end_assignment(db, ACTOR, "ASG-NORTH", "2027-12-31", "plant relocates")
    assert ended["status"] == "ended"
    assert ended["effective_to"] == "2027-12-31"
    assert ended["ended_by"] == ACTOR
    with pytest.raises(StateError, match="already ended"):
        intl_countries.end_assignment(db, ACTOR, "ASG-NORTH", "2027-12-31", "again")
    # A successor starting the next day does not overlap history.
    successor = intl_countries.add_assignment(
        db,
        ACTOR,
        "ASG-NORTH-2",
        "NORTH",
        "EG",
        "primary",
        "Africa/Cairo",
        "2028-01-01",
    )
    assert successor["country_code"] == "EG"
    # But one starting on the last day of the old range does.
    with pytest.raises(ConflictError):
        intl_countries.add_assignment(
            db,
            ACTOR,
            "ASG-NORTH-3",
            "DELTA",
            "UK",
            "primary",
            "Europe/London",
            "2028-01-01",
        )


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_assignment_end_before_start_refused(db: Database) -> None:
    registry(db)
    with pytest.raises(StateError, match="before it starts"):
        intl_countries.end_assignment(db, ACTOR, "ASG-DELTA", "2026-12-31", "oops")


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_retire_country_blocked_by_live_assignment(db: Database) -> None:
    registry(db)
    with pytest.raises(StateError, match="active plant assignment"):
        intl_countries.retire_country(db, ACTOR, "UK")
    intl_countries.end_assignment(db, ACTOR, "ASG-NORTH", "2027-12-31", "moved")
    retired = intl_countries.retire_country(db, ACTOR, "UK")
    assert retired["status"] == "retired"
    with pytest.raises(StateError, match="retired"):
        intl_countries.require_active_country(db, "UK")
    with pytest.raises(StateError, match="already retired"):
        intl_countries.retire_country(db, ACTOR, "UK")


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_commodity_code_shape(db: Database) -> None:
    registry(db)
    for bad_code in ("630", "63022", "6302.2", "ABCD", "6302.21.00.00.00"):
        with pytest.raises(ValidationError, match="commodity code"):
            intl_tariffs.add_commodity(db, ACTOR, bad_code, "x", "piece")
    row = intl_tariffs.add_commodity(db, ACTOR, "6302.21.00", "Bed linen", "piece")
    assert row["code"] == "6302.21.00"
    with pytest.raises(ValidationError, match="duty unit"):
        intl_tariffs.add_commodity(db, ACTOR, "6302.60", "Towels", "pallet")


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_tariff_overlap_and_lane_rules(db: Database) -> None:
    registry(db)
    tariffs(db)
    with pytest.raises(ConflictError, match="already prices UK->EG"):
        intl_tariffs.add_tariff(
            db,
            ACTOR,
            "T-2",
            "UK",
            "EG",
            "6302.21",
            1000,
            0,
            0,
            "2027-07-01",
            "",
            "overlap",
        )
    with pytest.raises(ValidationError, match="two different countries"):
        intl_tariffs.add_tariff(
            db,
            ACTOR,
            "T-3",
            "UK",
            "UK",
            "6302.21",
            1000,
            0,
            0,
            "2027-01-01",
            "",
            "domestic",
        )
    # The reverse lane is a different lane and prices independently.
    reverse = intl_tariffs.add_tariff(
        db,
        ACTOR,
        "T-EG-UK-SHEET",
        "EG",
        "UK",
        "6302.21",
        0,
        0,
        0,
        "2027-01-01",
        "",
        "duty-free return lane",
    )
    assert reverse["rate_bps"] == 0
    lanes = intl_tariffs.list_tariffs(db, origin_country="UK", dest_country="EG")
    assert [t["code"] for t in lanes] == ["T-UK-EG-SHEET", "T-UK-EG-TOWEL"]


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_tariff_successor_after_closed_range(db: Database) -> None:
    registry(db)
    intl_tariffs.add_commodity(db, ACTOR, "6302.21", "Bed linen", "piece")
    intl_tariffs.add_tariff(
        db,
        ACTOR,
        "T-2027",
        "UK",
        "EG",
        "6302.21",
        1200,
        30,
        500,
        "2027-01-01",
        "2027-12-31",
        "2027 table",
    )
    intl_tariffs.add_tariff(
        db,
        ACTOR,
        "T-2028",
        "UK",
        "EG",
        "6302.21",
        1000,
        25,
        500,
        "2028-01-01",
        "",
        "2028 table",
    )
    quote_2027 = intl_tariffs.duty_quote(db, "UK", "EG", "6302.21", 100, 1250, "2027-06-01")
    quote_2028 = intl_tariffs.duty_quote(db, "UK", "EG", "6302.21", 100, 1250, "2028-06-01")
    assert quote_2027["tariff_code"] == "T-2027"
    assert quote_2027["duty_cents"] == 18000
    assert quote_2028["tariff_code"] == "T-2028"
    # 125000 * 1000bps = 12500, plus 25c x 100 = 2500.
    assert quote_2028["duty_cents"] == 15000


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_duty_quote_exact_arithmetic(db: Database) -> None:
    registry(db)
    tariffs(db)
    quote = intl_tariffs.duty_quote(db, "UK", "EG", "6302.21", 100, 1250, "2027-02-01")
    assert quote["found"] is True
    assert quote["declared_cents"] == 125000
    assert quote["duty_cents"] == 18000
    assert quote["landed_cents"] == 143000
    # Minimum binds on the towel lane: 800 ad-valorem < 1000 minimum.
    towel = intl_tariffs.duty_quote(db, "UK", "EG", "6302.60", 40, 400, "2027-02-01")
    assert towel["duty_cents"] == 1000


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_duty_quote_rounding_half_away_from_zero(db: Database) -> None:
    registry(db)
    intl_tariffs.add_commodity(db, ACTOR, "6302.21", "Bed linen", "piece")
    intl_tariffs.add_tariff(
        db,
        ACTOR,
        "T-ROUND",
        "UK",
        "EG",
        "6302.21",
        333,
        0,
        0,
        "2027-01-01",
        "",
        "rounding probe",
    )
    # Declared 150c at 333 bps = 4.995c -> 5c, rounded once.
    quote = intl_tariffs.duty_quote(db, "UK", "EG", "6302.21", 1, 150, "2027-02-01")
    assert quote["duty_cents"] == 5
    # Declared 50c at 100 bps would be exactly half a cent -> 1c.
    intl_tariffs.add_commodity(db, ACTOR, "6302.60", "Towels", "piece")
    intl_tariffs.add_tariff(
        db,
        ACTOR,
        "T-HALF",
        "UK",
        "EG",
        "6302.60",
        100,
        0,
        0,
        "2027-01-01",
        "",
        "half-cent probe",
    )
    half = intl_tariffs.duty_quote(db, "UK", "EG", "6302.60", 1, 50, "2027-02-01")
    assert half["duty_cents"] == 1


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_duty_quote_unpriced_lane_is_not_zero(db: Database) -> None:
    registry(db)
    tariffs(db)
    quote = intl_tariffs.duty_quote(db, "EG", "UK", "6302.21", 10, 1000, "2027-02-01")
    assert quote["found"] is False
    assert "duty_cents" not in quote
    # Before the rate's effective date is equally unpriced.
    early = intl_tariffs.duty_quote(db, "UK", "EG", "6302.21", 10, 1000, "2026-12-31")
    assert early["found"] is False


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_duty_quote_rejects_float_money_and_bool_quantity(db: Database) -> None:
    registry(db)
    tariffs(db)
    with pytest.raises(ValidationError, match="integer cents"):
        intl_tariffs.duty_quote(
            db,
            "UK",
            "EG",
            "6302.21",
            10,
            12.5,
            "2027-02-01",  # type: ignore[arg-type]
        )
    with pytest.raises(ValidationError, match="whole number"):
        intl_tariffs.duty_quote(
            db,
            "UK",
            "EG",
            "6302.21",
            True,
            1000,
            "2027-02-01",  # type: ignore[arg-type]
        )
    with pytest.raises(ValidationError, match="rate bps"):
        intl_tariffs.add_tariff(
            db,
            ACTOR,
            "T-BAD",
            "EG",
            "UK",
            "6302.21",
            10001,
            0,
            0,
            "2027-01-01",
            "",
            "over 100 percent",
        )


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_assignment_on_boundaries(db: Database) -> None:
    from datetime import date

    registry(db)
    uk = intl_countries.get_country(db, "UK")
    plant = db.query_one("SELECT id FROM plants WHERE code = 'NORTH'")
    assert plant is not None
    assert (
        intl_countries.assignment_on(db, int(plant["id"]), int(uk["id"]), date(2026, 12, 31))
        is None
    )
    found = intl_countries.assignment_on(db, int(plant["id"]), int(uk["id"]), date(2027, 1, 1))
    assert found is not None
    assert found["code"] == "ASG-NORTH"
    assert found["timezone"] == "Europe/London"


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_tariff_effective_boundary_dates(db: Database) -> None:
    registry(db)
    intl_tariffs.add_commodity(db, ACTOR, "6302.21", "Bed linen", "piece")
    intl_tariffs.add_tariff(
        db,
        ACTOR,
        "T-BOUND",
        "UK",
        "EG",
        "6302.21",
        1000,
        0,
        0,
        "2027-03-01",
        "2027-03-31",
        "march only",
    )
    first = intl_tariffs.duty_quote(db, "UK", "EG", "6302.21", 10, 1000, "2027-03-01")
    last = intl_tariffs.duty_quote(db, "UK", "EG", "6302.21", 10, 1000, "2027-03-31")
    after = intl_tariffs.duty_quote(db, "UK", "EG", "6302.21", 10, 1000, "2027-04-01")
    assert first["found"] is True and first["duty_cents"] == 1000
    assert last["found"] is True
    assert after["found"] is False


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_duty_free_lane_quotes_zero(db: Database) -> None:
    registry(db)
    tariffs(db)
    intl_tariffs.add_tariff(
        db,
        ACTOR,
        "T-FREE",
        "EG",
        "UK",
        "6302.21",
        0,
        0,
        0,
        "2027-01-01",
        "",
        "duty-free return lane",
    )
    quote = intl_tariffs.duty_quote(db, "EG", "UK", "6302.21", 10, 1000, "2027-02-01")
    assert quote["found"] is True
    assert quote["duty_cents"] == 0
    assert quote["landed_cents"] == 10000


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_duty_table_minimum_transition(db: Database) -> None:
    registry(db)
    tariffs(db)
    table = intl_tariffs.duty_table(db, "UK", "EG", "6302.60", 400, (10, 40, 100), "2027-02-01")
    assert table["found"] is True
    rows = table["rows"]
    assert isinstance(rows, list)
    # 500 bps of declared: 10->200, 40->800, 100->2000; minimum 1000
    # binds for the first two quantities only.
    assert [row["duty_cents"] for row in rows] == [1000, 1000, 2000]
    assert [row["minimum_binds"] for row in rows] == [True, True, False]
    unpriced = intl_tariffs.duty_table(db, "EG", "UK", "6302.60", 400, (10,), "2027-02-01")
    assert unpriced["found"] is False
    assert unpriced["rows"] == []
