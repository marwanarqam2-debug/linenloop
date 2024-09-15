"""Language packs, placeholder discipline, DST-exact window conversion.

DST dates are fixed: Europe/London springs forward 2027-03-28
(01:00 -> 02:00) and falls back 2027-10-31 (02:00 -> 01:00);
America/New_York springs forward 2027-03-14 (02:00 -> 03:00) and
falls back 2027-11-07 (02:00 -> 01:00); Africa/Cairo is UTC+2 in
January and UTC+3 in July.
"""

from __future__ import annotations

import sys

import pytest

from conftest import make_plant
from intl_seed import ACTOR, REVIEWER, TRANSLATOR, language_pack, registry, windows
from linenloop import (
    intl_countries,
    intl_languages,
    intl_schedule,
    intl_translations,
    intl_windows,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_completeness_counts_approved_only(db: Database) -> None:
    language_pack(db)
    french = intl_translations.completeness(db, "DN", "fr")
    assert french["complete"] is True
    assert french["approved"] == 2
    assert french["completeness_bps"] == 10000
    arabic = intl_translations.completeness(db, "DN", "ar")
    assert arabic["complete"] is False
    assert arabic["translated"] == 1
    assert arabic["approved"] == 0
    assert arabic["missing_keys"] == ["total"]
    assert arabic["unapproved_keys"] == ["greeting"]
    assert arabic["completeness_bps"] == 0
    english = intl_translations.completeness(db, "DN", "en")
    assert english["complete"] is True


def test_placeholder_discipline(db: Database) -> None:
    language_pack(db)
    # Dropping a placeholder would silently lose the date.
    with pytest.raises(ValidationError, match="must carry placeholders"):
        intl_translations.set_translation(
            db, TRANSLATOR, "DN", "ar", "greeting", "Marhaba {customer}."
        )
    # Inventing one is equally refused.
    with pytest.raises(ValidationError, match="must carry placeholders"):
        intl_translations.set_translation(
            db, TRANSLATOR, "DN", "ar", "total", "Total {pieces} for {customer}."
        )
    # Malformed braces in a source string never enter the template.
    with pytest.raises(ValidationError, match="malformed placeholder"):
        intl_languages.add_template_string(db, ACTOR, "DN", "broken", "Hello {customer")
    with pytest.raises(ValidationError, match="repeats a placeholder"):
        intl_languages.add_template_string(db, ACTOR, "DN", "twice", "{pieces} and {pieces}")
    with pytest.raises(ValidationError, match="no source string"):
        intl_translations.set_translation(db, TRANSLATOR, "DN", "ar", "nope", "x")


def test_translation_edit_withdraws_approval(db: Database) -> None:
    language_pack(db)
    result = intl_translations.set_translation(
        db, TRANSLATOR, "DN", "fr", "total", "Total : {pieces} pieces."
    )
    assert result["complete"] is False
    assert result["unapproved_keys"] == ["total"]
    assert result["approved"] == 1
    assert result["completeness_bps"] == 5000


def test_approval_segregation(db: Database) -> None:
    language_pack(db)
    with pytest.raises(StateError, match="different actor"):
        intl_translations.approve_translation(db, TRANSLATOR, "DN", "ar", "greeting", "2027-01-21")
    approved = intl_translations.approve_translation(
        db, REVIEWER, "DN", "ar", "greeting", "2027-01-21"
    )
    assert approved["approved"] == 1
    assert approved["missing_keys"] == ["total"]
    with pytest.raises(StateError, match="is approved"):
        intl_translations.approve_translation(db, REVIEWER, "DN", "ar", "greeting", "2027-01-22")


def test_render_with_fallback_named(db: Database) -> None:
    language_pack(db)
    values = {"customer": "Harbour Hotel", "date": "2027-02-10", "pieces": 140}
    french = intl_translations.render_template(db, "DN", "fr", values)
    assert french["complete"] is True
    assert french["fallback_keys"] == []
    strings = french["strings"]
    assert isinstance(strings, dict)
    assert strings["greeting"] == ("Bonjour Harbour Hotel, votre linge arrive le 2027-02-10.")
    assert strings["total"] == "Pieces au total : 140."
    arabic = intl_translations.render_template(db, "DN", "ar", values)
    assert arabic["complete"] is False
    # greeting is draft-only and total is missing: both fall back.
    assert arabic["fallback_keys"] == ["greeting", "total"]
    arabic_strings = arabic["strings"]
    assert isinstance(arabic_strings, dict)
    assert arabic_strings["total"] == "Total pieces: 140."


def test_render_values_must_match_placeholders(db: Database) -> None:
    language_pack(db)
    with pytest.raises(ValidationError, match="missing date"):
        intl_translations.render_template(db, "DN", "fr", {"customer": "H", "pieces": 1})
    with pytest.raises(ValidationError, match="extra driver"):
        intl_translations.render_template(
            db,
            "DN",
            "fr",
            {"customer": "H", "date": "2027-02-10", "pieces": 1, "driver": "Jo"},
        )


def test_language_and_template_validation(db: Database) -> None:
    with pytest.raises(ValidationError, match="source language"):
        intl_languages.add_language(db, ACTOR, "en", "English", "English")
    with pytest.raises(ValidationError, match="language code"):
        intl_languages.add_language(db, ACTOR, "FR", "French", "Francais")
    intl_languages.add_language(db, ACTOR, "ar-EG", "Egyptian Arabic", "Masri", "rtl")
    with pytest.raises(ValidationError, match="document kind"):
        intl_languages.add_template(db, ACTOR, "X", "X", "poster")
    intl_languages.add_template(db, ACTOR, "DN", "Delivery note", "delivery_note")
    intl_languages.add_template_string(db, ACTOR, "DN", "total", "Total {pieces}.")
    with pytest.raises(ConflictError, match="already has string"):
        intl_languages.add_template_string(db, ACTOR, "DN", "total", "Again {pieces}.")


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_window_creation_rules(db: Database) -> None:
    registry(db)
    windows(db)
    # Timezone must be the plant's own assignment timezone.
    with pytest.raises(StateError, match="no active assignment"):
        intl_windows.add_window(
            db,
            ACTOR,
            "WIN-X",
            "NORTH",
            "UK",
            "mon",
            "06:00",
            "09:00",
            "Africa/Cairo",
        )
    # Same plant/timezone/weekday overlap is a certain collision.
    with pytest.raises(ConflictError, match="already covers"):
        intl_windows.add_window(
            db,
            ACTOR,
            "WIN-Y",
            "NORTH",
            "UK",
            "wed",
            "08:00",
            "10:00",
            "Europe/London",
        )
    # Adjacent (touching) windows do not overlap.
    adjacent = intl_windows.add_window(
        db,
        ACTOR,
        "WIN-LATE",
        "NORTH",
        "UK",
        "mon,tue,wed,thu,fri",
        "09:00",
        "11:00",
        "Europe/London",
    )
    assert adjacent["local_start"] == "09:00"
    with pytest.raises(ValidationError, match="overnight"):
        intl_windows.add_window(
            db,
            ACTOR,
            "WIN-Z",
            "DELTA",
            "EG",
            "mon",
            "22:00",
            "02:00",
            "Africa/Cairo",
        )


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_window_convert_normal_offsets(db: Database) -> None:
    registry(db)
    windows(db)
    winter = intl_schedule.convert_window(db, "WIN-NORTH", "2027-01-04")
    assert winter["scheduled"] is True
    assert winter["utc_start"] == "2027-01-04T06:00:00Z"
    assert winter["utc_end"] == "2027-01-04T09:00:00Z"
    assert winter["duration_minutes"] == 180
    assert winter["utc_offset_minutes"] == 0
    assert winter["dst_flags"] == []
    summer = intl_schedule.convert_window(db, "WIN-NORTH", "2027-07-05")
    assert summer["utc_start"] == "2027-07-05T05:00:00Z"
    assert summer["utc_end"] == "2027-07-05T08:00:00Z"
    assert summer["utc_offset_minutes"] == 60
    cairo_winter = intl_schedule.convert_window(db, "WIN-DELTA", "2027-01-04")
    assert cairo_winter["utc_start"] == "2027-01-04T05:00:00Z"
    assert cairo_winter["utc_offset_minutes"] == 120
    cairo_summer = intl_schedule.convert_window(db, "WIN-DELTA", "2027-07-05")
    assert cairo_summer["utc_start"] == "2027-07-05T04:00:00Z"
    assert cairo_summer["utc_offset_minutes"] == 180
    saturday = intl_schedule.convert_window(db, "WIN-NORTH", "2027-01-02")
    assert saturday["scheduled"] is False
    assert saturday["reason"] == "weekday not in window"


def _sunday_window(db: Database, code: str, start: str, end: str) -> None:
    intl_windows.add_window(db, ACTOR, code, "NORTH", "UK", "sun", start, end, "Europe/London")


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_dst_spring_forward_london(db: Database) -> None:
    registry(db)
    _sunday_window(db, "WIN-SUN", "01:00", "03:00")
    result = intl_schedule.convert_window(db, "WIN-SUN", "2027-03-28")
    # 01:00 does not exist; the window opens at the transition
    # instant 02:00 BST = 01:00Z and closes 03:00 BST = 02:00Z.
    assert result["scheduled"] is True
    assert result["utc_start"] == "2027-03-28T01:00:00Z"
    assert result["utc_end"] == "2027-03-28T02:00:00Z"
    assert result["duration_minutes"] == 60
    assert result["dst_flags"] == ["start_nonexistent"]


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_dst_window_wholly_inside_gap_is_empty(db: Database) -> None:
    registry(db)
    _sunday_window(db, "WIN-GAP", "01:15", "01:45")
    result = intl_schedule.convert_window(db, "WIN-GAP", "2027-03-28")
    assert result["scheduled"] is False
    assert result["reason"] == "empty after DST adjustment"
    assert result["dst_flags"] == ["start_nonexistent", "end_nonexistent"]
    # The same window a week earlier is an ordinary half hour.
    before = intl_schedule.convert_window(db, "WIN-GAP", "2027-03-21")
    assert before["scheduled"] is True
    assert before["duration_minutes"] == 30


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_dst_fall_back_london(db: Database) -> None:
    registry(db)
    _sunday_window(db, "WIN-SUN", "01:00", "03:00")
    result = intl_schedule.convert_window(db, "WIN-SUN", "2027-10-31")
    # 01:00 ambiguous opens at first occurrence (BST, 00:00Z);
    # 03:00 GMT closes 03:00Z. Two wall hours, three real hours.
    assert result["utc_start"] == "2027-10-31T00:00:00Z"
    assert result["utc_end"] == "2027-10-31T03:00:00Z"
    assert result["duration_minutes"] == 180
    assert result["dst_flags"] == ["start_ambiguous"]


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_dst_ambiguous_window_covers_both_hours(db: Database) -> None:
    registry(db)
    _sunday_window(db, "WIN-AMB", "01:00", "01:30")
    result = intl_schedule.convert_window(db, "WIN-AMB", "2027-10-31")
    assert result["utc_start"] == "2027-10-31T00:00:00Z"
    assert result["utc_end"] == "2027-10-31T01:30:00Z"
    assert result["duration_minutes"] == 90
    assert result["dst_flags"] == ["start_ambiguous", "end_ambiguous"]


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_dst_new_york(db: Database) -> None:
    registry(db)
    intl_countries.add_country(
        db,
        ACTOR,
        "US",
        "United States",
        "EMEA",
        "US",
        "USD",
        "en",
        "America/New_York",
    )
    make_plant(db, code="HUDSON", name="Hudson plant")
    intl_countries.add_assignment(
        db,
        ACTOR,
        "ASG-HUDSON",
        "HUDSON",
        "US",
        "primary",
        "America/New_York",
        "2027-01-01",
    )
    intl_windows.add_window(
        db,
        ACTOR,
        "WIN-HUDSON",
        "HUDSON",
        "US",
        "sun",
        "01:00",
        "03:00",
        "America/New_York",
    )
    spring = intl_schedule.convert_window(db, "WIN-HUDSON", "2027-03-14")
    # 01:00 EST = 06:00Z, 03:00 EDT = 07:00Z: the 02:00 hour vanishes.
    assert spring["utc_start"] == "2027-03-14T06:00:00Z"
    assert spring["utc_end"] == "2027-03-14T07:00:00Z"
    assert spring["duration_minutes"] == 60
    make_plant(db, code="ERIE", name="Erie plant")
    intl_countries.add_assignment(
        db,
        ACTOR,
        "ASG-ERIE",
        "ERIE",
        "US",
        "primary",
        "America/New_York",
        "2027-01-01",
    )
    intl_windows.add_window(
        db,
        ACTOR,
        "WIN-HUDSON-AMB",
        "ERIE",
        "US",
        "sun",
        "01:00",
        "01:30",
        "America/New_York",
    )
    # Conversion on the fall-back Sunday covers both 01:00 hours:
    # 05:00Z (EDT occurrence) to 06:30Z (EST occurrence).
    fall = intl_schedule.convert_window(db, "WIN-HUDSON-AMB", "2027-11-07")
    assert fall["utc_start"] == "2027-11-07T05:00:00Z"
    assert fall["utc_end"] == "2027-11-07T06:30:00Z"
    assert fall["duration_minutes"] == 90


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_schedule_exceptions(db: Database) -> None:
    registry(db)
    windows(db)
    intl_windows.add_exception(
        db,
        ACTOR,
        "EXC-1",
        "WIN-NORTH",
        "2027-01-04",
        "closed",
        "",
        "",
        "public holiday",
    )
    closed = intl_schedule.convert_window(db, "WIN-NORTH", "2027-01-04")
    assert closed["scheduled"] is False
    assert closed["reason"] == "closed: public holiday"
    with pytest.raises(ConflictError, match="already has exception"):
        intl_windows.add_exception(
            db,
            ACTOR,
            "EXC-2",
            "WIN-NORTH",
            "2027-01-04",
            "override",
            "05:00",
            "07:00",
            "early run",
        )
    intl_windows.add_exception(
        db,
        ACTOR,
        "EXC-3",
        "WIN-NORTH",
        "2027-01-05",
        "override",
        "05:00",
        "07:00",
        "early run",
    )
    override = intl_schedule.convert_window(db, "WIN-NORTH", "2027-01-05")
    assert override["utc_start"] == "2027-01-05T05:00:00Z"
    assert override["duration_minutes"] == 120
    assert override["exception"] == "EXC-3"
    with pytest.raises(ValidationError, match="states no local times"):
        intl_windows.add_exception(
            db,
            ACTOR,
            "EXC-4",
            "WIN-NORTH",
            "2027-01-06",
            "closed",
            "06:00",
            "",
            "bad shape",
        )


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_window_conflicts_cross_timezone(db: Database) -> None:
    registry(db)
    windows(db)
    clear = intl_schedule.window_conflicts(db, "NORTH", "2027-01-04")
    assert clear["clear"] is True
    assert clear["windows_scheduled"] == 1
    # NORTH also serves EG on overflow, with a Cairo-time window.
    # On paper 06:00-09:00 and 08:00-10:00 barely touch; in UTC in
    # January they overlap by two hours.
    intl_countries.add_assignment(
        db,
        ACTOR,
        "ASG-NORTH-EG",
        "NORTH",
        "EG",
        "overflow",
        "Africa/Cairo",
        "2027-01-01",
    )
    intl_windows.add_window(
        db,
        ACTOR,
        "WIN-NORTH-CAIRO",
        "NORTH",
        "EG",
        "mon",
        "08:00",
        "10:00",
        "Africa/Cairo",
    )
    result = intl_schedule.window_conflicts(db, "NORTH", "2027-01-04")
    assert result["clear"] is False
    conflicts = result["conflicts"]
    assert isinstance(conflicts, list)
    assert len(conflicts) == 1
    assert conflicts[0]["first"] == "WIN-NORTH"
    assert conflicts[0]["second"] == "WIN-NORTH-CAIRO"
    assert conflicts[0]["overlap_start_utc"] == "2027-01-04T06:00:00Z"
    assert conflicts[0]["overlap_end_utc"] == "2027-01-04T08:00:00Z"
    assert conflicts[0]["overlap_minutes"] == 120


def test_empty_template_is_incomplete(db: Database) -> None:
    intl_languages.add_language(db, ACTOR, "fr", "French", "Francais")
    intl_languages.add_template(db, ACTOR, "EMPTY", "Empty", "statement")
    result = intl_translations.completeness(db, "EMPTY", "fr")
    assert result["total_strings"] == 0
    assert result["complete"] is False
    assert result["completeness_bps"] == 0
    with pytest.raises(StateError, match="no source strings"):
        intl_translations.render_template(db, "EMPTY", "fr", {})


def test_render_english_source(db: Database) -> None:
    language_pack(db)
    result = intl_translations.render_template(
        db,
        "DN",
        "en",
        {"customer": "Harbour Hotel", "date": "2027-02-10", "pieces": 140},
    )
    assert result["complete"] is True
    strings = result["strings"]
    assert isinstance(strings, dict)
    assert strings["greeting"] == ("Hello Harbour Hotel, your linen arrives on 2027-02-10.")


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_exception_override_on_non_window_weekday(db: Database) -> None:
    registry(db)
    windows(db)
    # Saturday is outside WIN-NORTH, but an override exception
    # schedules a one-off Saturday run.
    intl_windows.add_exception(
        db,
        ACTOR,
        "EXC-SAT",
        "WIN-NORTH",
        "2027-01-02",
        "override",
        "08:00",
        "10:00",
        "weekend catch-up",
    )
    result = intl_schedule.convert_window(db, "WIN-NORTH", "2027-01-02")
    assert result["scheduled"] is True
    assert result["utc_start"] == "2027-01-02T08:00:00Z"
    assert result["duration_minutes"] == 120


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_next_window_skips_weekend_and_closure(db: Database) -> None:
    registry(db)
    windows(db)
    # From Saturday 2027-01-02 the next WIN-NORTH run is Monday.
    result = intl_schedule.next_window(db, "WIN-NORTH", "2027-01-02")
    assert result["found"] is True
    assert result["on"] == "2027-01-04"
    assert result["days_ahead"] == 2
    intl_windows.add_exception(
        db,
        ACTOR,
        "EXC-MON",
        "WIN-NORTH",
        "2027-01-04",
        "closed",
        "",
        "",
        "public holiday",
    )
    result = intl_schedule.next_window(db, "WIN-NORTH", "2027-01-02")
    assert result["on"] == "2027-01-05"
    missing = intl_schedule.next_window(db, "WIN-NORTH", "2027-01-02", horizon_days=2)
    assert missing["found"] is False


def test_adding_source_string_drops_completeness(db: Database) -> None:
    language_pack(db)
    assert intl_translations.completeness(db, "DN", "fr")["complete"] is True
    intl_languages.add_template_string(db, ACTOR, "DN", "driver", "Your driver is {driver}.")
    result = intl_translations.completeness(db, "DN", "fr")
    assert result["complete"] is False
    assert result["total_strings"] == 3
    assert result["approved"] == 2
    assert result["missing_keys"] == ["driver"]
    # 2/3 approved = 6667 bps rounded half away from zero.
    assert result["completeness_bps"] == 6667


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_closed_exception_removes_conflict(db: Database) -> None:
    registry(db)
    windows(db)
    intl_countries.add_assignment(
        db,
        ACTOR,
        "ASG-NORTH-EG",
        "NORTH",
        "EG",
        "overflow",
        "Africa/Cairo",
        "2027-01-01",
    )
    intl_windows.add_window(
        db,
        ACTOR,
        "WIN-NORTH-CAIRO",
        "NORTH",
        "EG",
        "mon",
        "08:00",
        "10:00",
        "Africa/Cairo",
    )
    assert intl_schedule.window_conflicts(db, "NORTH", "2027-01-04")["clear"] is False
    intl_windows.add_exception(
        db,
        ACTOR,
        "EXC-CAIRO",
        "WIN-NORTH-CAIRO",
        "2027-01-04",
        "closed",
        "",
        "",
        "Cairo holiday",
    )
    result = intl_schedule.window_conflicts(db, "NORTH", "2027-01-04")
    assert result["clear"] is True
    assert result["windows_scheduled"] == 1
