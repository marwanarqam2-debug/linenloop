"""Shift-pattern templates: cycles, fatigue and rotation rules.

A pattern is a repeating cycle of day slots -- early, late, night
or rest, each work slot with a start minute and duration -- plus
the rules it must satisfy: longest run of work days, shortest
rest between shifts (the eleven-hour rule by default), longest
run of nights, and average weekly minutes. Every derived quantity
is computed once, exactly, over the cycle treated as circular
(the rest after the last slot is the rest before the first):
work and rest days, nights, weekend work against the anchor
weekday, longest runs, minimum rest, and a transparent fatigue
score in points -- nights, early starts, late finishes, long
shifts, long runs and quick returns each contribute stated
points, so two patterns can be compared and the comparison
audited. A pattern with rule violations cannot activate; the
violations are named, not just counted, by ``evaluate_pattern``.
Assigning named staff to shifts stays with rostering; this is
the template layer above it.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, ValidationError
from linenloop.people2_common import (
    insert_child_row,
    require_count,
    round_div,
    stamp,
)
from linenloop.records import (
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
)

SHIFT_KINDS = ("early", "late", "night", "rest")
PATTERN_STATUSES = ("draft", "active", "retired")
TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("retired",),
    "retired": (),
}
_DEFAULTS = {"early": (360, 480), "late": (840, 480), "night": (1320, 480), "rest": (0, 0)}
_CODES = {"E": "early", "L": "late", "N": "night", "R": "rest"}

_SELECT = "SELECT x.* FROM people2_shift_patterns x"

Slot = tuple[str, int, int]


def parse_slots(text: str) -> list[Slot]:
    """``E,E,L,L,N,N,R,R`` with optional ``kind:start:duration``."""
    slots: list[Slot] = []
    for part in text.split(","):
        token = part.strip()
        if not token:
            raise ValidationError("slots must be comma-separated shift codes")
        pieces = token.split(":")
        kind = _CODES.get(pieces[0].upper(), pieces[0].lower())
        if kind not in SHIFT_KINDS:
            raise ValidationError(f"unknown shift kind in slots: {pieces[0]!r}")
        start, duration = _DEFAULTS[kind]
        if len(pieces) == 3:
            try:
                start, duration = int(pieces[1]), int(pieces[2])
            except ValueError:
                raise ValidationError(
                    f"slot start and duration must be integers: {token!r}"
                ) from None
        elif len(pieces) != 1:
            raise ValidationError(f"slot must be kind or kind:start:duration: {token!r}")
        slots.append((kind, start, duration))
    if not slots:
        raise ValidationError("a pattern needs at least one slot")
    return slots


def _validate_slots(slots: list[Slot]) -> list[Slot]:
    if not 1 <= len(slots) <= 56:
        raise ValidationError("a pattern cycle is between 1 and 56 days")
    cleaned: list[Slot] = []
    for kind, start, duration in slots:
        kind = v.require_choice(kind, SHIFT_KINDS, "shift kind")
        start = require_count(start, "start minute", 0, 1439)
        duration = require_count(duration, "duration minutes", 0, 1440)
        if kind == "rest" and duration:
            raise ValidationError("a rest slot has no duration")
        if kind != "rest" and duration == 0:
            raise ValidationError(f"a {kind} slot needs a duration")
        cleaned.append((kind, start, duration))
    if all(kind == "rest" for kind, _, _ in cleaned):
        raise ValidationError("a pattern of only rest days covers nothing")
    if all(kind != "rest" for kind, _, _ in cleaned):
        raise ValidationError("a pattern with no rest day is not a rotation")
    return cleaned


def _max_run(flags: list[bool]) -> int:
    """Longest circular run of True; all-True is the whole cycle."""
    if all(flags):
        return len(flags)
    best = current = 0
    for flag in flags + flags:
        current = current + 1 if flag else 0
        best = max(best, current)
    return min(best, len(flags))


def _min_rest(slots: list[Slot]) -> int:
    """Shortest gap between one shift's end and the next start."""
    cycle = len(slots)
    work = [i for i, (kind, _, _) in enumerate(slots) if kind != "rest"]
    gaps: list[int] = []
    for pos, index in enumerate(work):
        nxt = work[(pos + 1) % len(work)]
        days = (nxt - index) % cycle or cycle
        _, start, duration = slots[index]
        gaps.append(days * 1440 + slots[nxt][1] - (start + duration))
    return min(gaps)


def pattern_metrics(slots: list[Slot], anchor_weekday: int) -> Row:
    """Every derived quantity of a cycle, exact and circular."""
    cycle = len(slots)
    work = [kind != "rest" for kind, _, _ in slots]
    nights = [kind == "night" for kind, _, _ in slots]
    work_minutes = sum(duration for _, _, duration in slots)
    fatigue = 0
    for kind, start, duration in slots:
        if kind == "rest":
            continue
        if kind == "night":
            fatigue += 100
        if start < 420:
            fatigue += 50
        end = start + duration
        if kind != "night" and end > 1380:
            fatigue += 40
        if duration > 540:
            fatigue += (duration - 540) // 30 * 10
    max_work = _max_run(work)
    if max_work > 4:
        fatigue += (max_work - 4) * 30
    min_rest = _min_rest(slots)
    if min_rest < 720:
        fatigue += (720 - min_rest) // 60 * 20
    return {
        "cycle_days": cycle,
        "work_days": sum(work),
        "rest_days": cycle - sum(work),
        "night_shifts": sum(nights),
        "weekend_work_days": sum(
            1 for i, flag in enumerate(work) if flag and (anchor_weekday + i) % 7 >= 5
        ),
        "work_minutes": work_minutes,
        "avg_weekly_minutes": round_div(work_minutes * 7, cycle),
        "max_consecutive_work": max_work,
        "max_consecutive_nights": _max_run(nights),
        "min_rest_minutes": min_rest,
        "fatigue_points": fatigue,
    }


def _violations(metrics: Row, limits: Row) -> list[str]:
    found: list[str] = []
    if int(metrics["max_consecutive_work"]) > int(limits["max_consecutive_work_limit"]):
        found.append(
            f"max consecutive work {metrics['max_consecutive_work']}"
            f" exceeds {limits['max_consecutive_work_limit']}"
        )
    if int(metrics["min_rest_minutes"]) < int(limits["min_rest_limit_minutes"]):
        found.append(
            f"min rest {metrics['min_rest_minutes']} minutes"
            f" below {limits['min_rest_limit_minutes']}"
        )
    if int(metrics["max_consecutive_nights"]) > int(limits["max_nights_limit"]):
        found.append(
            f"max consecutive nights {metrics['max_consecutive_nights']}"
            f" exceeds {limits['max_nights_limit']}"
        )
    if int(metrics["avg_weekly_minutes"]) > int(limits["max_weekly_minutes_limit"]):
        found.append(
            f"average weekly minutes {metrics['avg_weekly_minutes']}"
            f" exceeds {limits['max_weekly_minutes_limit']}"
        )
    return found


@mutation
def add_pattern(
    db: Database,
    actor: str,
    code: str,
    name: str,
    slots: list[Slot],
    anchor_weekday: int = 0,
    max_consecutive_work_limit: int = 6,
    min_rest_limit_minutes: int = 660,
    max_nights_limit: int = 4,
    max_weekly_minutes_limit: int = 2880,
) -> Row:
    cleaned = _validate_slots(slots)
    anchor = require_count(anchor_weekday, "anchor weekday", 0, 6)
    limits = {
        "max_consecutive_work_limit": require_count(
            max_consecutive_work_limit, "max consecutive work limit", 1, 56
        ),
        "min_rest_limit_minutes": require_count(
            min_rest_limit_minutes, "min rest limit minutes", 0, 10080
        ),
        "max_nights_limit": require_count(max_nights_limit, "max nights limit", 0, 56),
        "max_weekly_minutes_limit": require_count(
            max_weekly_minutes_limit, "max weekly minutes limit", 1, 10080
        ),
    }
    metrics = pattern_metrics(cleaned, anchor)
    violations = _violations(metrics, limits)
    pattern_id = create_coded(
        db,
        actor,
        "people2_shift_patterns",
        "people2_shift_pattern",
        "shift pattern",
        {
            "code": v.require_code(code, "pattern code"),
            "name": v.require_text(name, "pattern name"),
            "anchor_weekday": anchor,
            **metrics,
            **limits,
            "violation_count": len(violations),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    for index, (kind, start, duration) in enumerate(cleaned):
        insert_child_row(
            db,
            "people2_pattern_slots",
            {
                "pattern_id": pattern_id,
                "day_index": index,
                "shift_kind": kind,
                "start_minute": start,
                "duration_minutes": duration,
            },
        )
    return get_pattern(db, code)


def get_pattern(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "shift pattern")


def list_patterns(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, PATTERN_STATUSES)
    return list_select(db, _SELECT, "x.fatigue_points, x.code", limit, ("x.status", cleaned))


def pattern_slots(db: Database, pattern_id: int) -> list[Slot]:
    rows = db.query(
        "SELECT shift_kind, start_minute, duration_minutes"
        " FROM people2_pattern_slots WHERE pattern_id = ? ORDER BY day_index",
        (pattern_id,),
    )
    return [
        (str(r["shift_kind"]), int(r["start_minute"]), int(r["duration_minutes"])) for r in rows
    ]


def evaluate_pattern(db: Database, code: str) -> Row:
    pattern = get_pattern(db, code)
    slots = pattern_slots(db, int(pattern["id"]))
    metrics = pattern_metrics(slots, int(pattern["anchor_weekday"]))
    violations = _violations(metrics, pattern)
    return {
        **pattern,
        "slots": ",".join(kind[0].upper() for kind, _, _ in slots),
        "violations": violations,
        "compliant": not violations,
    }


@mutation
def set_pattern_status(db: Database, actor: str, code: str, status: str) -> Row:
    pattern = get_pattern(db, code)
    if status.strip().lower() == "active" and int(pattern["violation_count"]) > 0:
        violations = evaluate_pattern(db, code)["violations"]
        raise ConflictError(f"pattern {code} breaks its rules: {'; '.join(violations)}")
    move_status(
        db,
        actor,
        "people2_shift_patterns",
        "people2_shift_pattern",
        "shift pattern",
        pattern,
        status,
        TRANSITIONS,
    )
    return get_pattern(db, code)
