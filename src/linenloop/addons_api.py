"""The platform API version registry and its lifecycle.

API versions are exact major.minor pairs moving through preview,
stable, deprecated and sunset. Preview may still change; stable
is a promise; deprecated starts the notice clock; sunset ends
support. Deprecation is a dated act carrying a notice and a
sunset date at least the version's minimum notice days ahead, so
tenants pinned to the version get the warning period policy
promised them, and the sunset move itself refuses before that
date. Skipping states is refused: nothing goes from preview
straight to sunset, because somebody may already be building on
the preview and deserves the same notice.

Only one preview and the newest stable are the working surface,
but the registry keeps every version: compatibility ranges on
listing versions name old APIs, and the matrix report needs the
full set to show where coverage ends.
"""

from __future__ import annotations

from datetime import date, timedelta

from linenloop import validation as v
from linenloop.addons_common import api_label, parse_api_version, require_count
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    stamp,
)

API_STATUSES = ("preview", "stable", "deprecated", "sunset")
_API_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "preview": ("stable", "deprecated"),
    "stable": ("deprecated",),
    "deprecated": ("sunset",),
    "sunset": (),
}
_API_SELECT = "SELECT x.* FROM addons_api_versions x"


def _decorate(row: Row) -> Row:
    row["label"] = api_label(int(row["major"]), int(row["minor"]))
    return row


@mutation
def add_api_version(
    db: Database,
    actor: str,
    code: str,
    version: str,
    released_on: str,
    min_notice_days: int = 180,
) -> Row:
    """Register a platform API version in preview.

    Versions register in increasing order: a new API below the
    highest registered one would rewrite history tenants already
    pinned against, so it is refused rather than sorted in.
    """
    code = v.require_code(code, "api version code")
    major, minor = parse_api_version(version)
    released = v.parse_date(released_on, "release date")
    require_count(min_notice_days, "minimum notice days", 1, 3650)
    top = db.query_one(
        "SELECT major, minor FROM addons_api_versions ORDER BY major DESC, minor DESC LIMIT 1"
    )
    if top and (major, minor) <= (int(top["major"]), int(top["minor"])):
        raise ConflictError(
            f"api version {api_label(major, minor)} is not above the highest"
            f" registered {api_label(int(top['major']), int(top['minor']))}"
        )
    create_coded(
        db,
        actor,
        "addons_api_versions",
        "addons_api_version",
        "api version",
        {
            "code": code,
            "major": major,
            "minor": minor,
            "released_on": released.isoformat(),
            "min_notice_days": min_notice_days,
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "version": api_label(major, minor)},
    )
    return get_api_version(db, code)


def get_api_version(db: Database, code: str) -> Row:
    return _decorate(fetch_coded_row(db, _API_SELECT, code, "api version"))


def list_api_versions(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, API_STATUSES)
    rows = list_select(db, _API_SELECT, "x.major, x.minor", limit, ("x.status", cleaned))
    return [_decorate(row) for row in rows]


def api_parts(row: Row) -> tuple[int, int]:
    """The exact major.minor pair of a stored API row."""
    return int(row["major"]), int(row["minor"])


@mutation
def move_api_version(
    db: Database,
    actor: str,
    code: str,
    status: str,
    on: str,
    sunset_on: str = "",
    notice: str = "",
) -> Row:
    """Move an API version one lifecycle step, dated and guarded.

    Stabilising needs only the date. Deprecating needs a notice
    tenants can act on and a sunset date at least the minimum
    notice days after the deprecation date. Sunsetting refuses
    before the promised sunset date and while enabled
    installations still pin the version, because ending support
    under running tenants is a migration project, not a flip.
    """
    row = get_api_version(db, code)
    target = v.require_choice(status, API_STATUSES, "status")
    day = v.parse_date(on, "move date")
    if day < date.fromisoformat(str(row["released_on"])):
        raise ValidationError("move date must not be before the release date")
    if target == row["status"]:
        raise StateError(f"api version {code} is already {target}")
    if target not in _API_TRANSITIONS[str(row["status"])]:
        raise StateError(f"api version {code} cannot move from {row['status']} to {target}")
    extra: dict[str, object] = {}
    if target == "deprecated":
        text = v.require_text(notice, "deprecation notice", 500)
        if not sunset_on.strip():
            raise ValidationError("deprecating needs a sunset date")
        sunset = v.parse_date(sunset_on, "sunset date")
        earliest = day + timedelta(days=int(row["min_notice_days"]))
        if sunset < earliest:
            raise ConflictError(
                f"sunset {sunset} gives less than the {row['min_notice_days']}-day"
                f" minimum notice from {day}; earliest is {earliest}"
            )
        extra = {
            "deprecated_on": day.isoformat(),
            "sunset_on": sunset.isoformat(),
            "notice": text,
        }
    if target == "sunset":
        promised = date.fromisoformat(str(row["sunset_on"]))
        if day < promised:
            raise ConflictError(
                f"api version {code} sunsets on {promised}; it cannot sunset on {day}"
            )
        live = db.query_one(
            "SELECT COUNT(*) AS n FROM addons_installations"
            " WHERE api_version_id = ? AND status = 'enabled'",
            (row["id"],),
        )
        if live and int(live["n"]) > 0:
            raise StateError(
                f"api version {code} still has {live['n']} enabled"
                " installation(s); migrate them before sunset"
            )
    assignments = ["status = ?"]
    params: list[object] = [target]
    for column, value in extra.items():
        assignments.append(f"{column} = ?")
        params.append(value)
    params.append(row["id"])
    db.execute(
        f"UPDATE addons_api_versions SET {', '.join(assignments)} WHERE id = ?",  # noqa: S608
        tuple(params),
    )
    audit_row(
        db,
        actor,
        "addons_api_version.status",
        "addons_api_version",
        int(row["id"]),
        {"code": code, "from": row["status"], "to": target, "on": day.isoformat()},
    )
    return get_api_version(db, code)


def sunset_exposure(db: Database, as_of: str, within_days: int = 90) -> list[Row]:
    """Deprecated APIs nearing sunset with installations still pinned.

    Already-past sunset dates stay in with negative days left:
    they are the overdue migrations, not rows to hide.
    """
    day = v.parse_date(as_of, "as of date")
    v.require_int(within_days, "within days", 0, 3650)
    horizon = (day + timedelta(days=within_days)).isoformat()
    rows = db.query(
        "SELECT a.code, a.major, a.minor, a.status, a.deprecated_on,"
        " a.sunset_on, a.notice,"
        " (SELECT COUNT(*) FROM addons_installations i"
        "   WHERE i.api_version_id = a.id AND i.status = 'enabled')"
        "  AS enabled_installs"
        " FROM addons_api_versions a"
        " WHERE a.status = 'deprecated' AND a.sunset_on <= ?"
        " ORDER BY a.sunset_on, a.code",
        (horizon,),
    )
    for row in rows:
        _decorate(row)
        row["days_left"] = (date.fromisoformat(str(row["sunset_on"])) - day).days
    return rows
