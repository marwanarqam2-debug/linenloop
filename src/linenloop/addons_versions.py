"""Listing versions: semver, changelog, API compatibility range.

Each version of a listing is an exact semantic version with a
changelog a tenant can read before upgrading, and an inclusive
compatibility range against platform API versions -- the oldest
API it runs on and the newest it has been checked against. The
range is stored as integer pairs beside the semver integers, so
ordering and coverage are exact tuple comparisons, never string
sorting where 1.10 would fall before 1.2.

A version is drafted, submitted into review, and then approved,
rejected or suspended by that review; the version row mirrors the
review outcome so install and publish guards read one status.
Drafting a version at or below an already approved one is
refused: the catalogue only moves forward, and a fix to an old
line is a new patch above it, not a rewrite of history. A
breaking version (major step, or minor before 1.0) must say so in
its changelog with the word breaking, because tenants pinning
versions deserve the warning in the text they actually read.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.addons_common import (
    api_label,
    breaking_between,
    compat_covers,
    parse_api_version,
    parse_semver,
    semver_text,
)
from linenloop.addons_listings import get_listing
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import create_coded, fetch_coded_row, list_select, stamp

VERSION_STATUSES = ("draft", "in_review", "approved", "rejected", "suspended")
_VERSION_SELECT = (
    "SELECT x.*, l.code AS listing_code, l.title AS listing_title,"
    " l.publisher, l.tier, l.status AS listing_status"
    " FROM addons_listing_versions x JOIN addons_listings l ON l.id = x.listing_id"
)


def _decorate(row: Row) -> Row:
    """Derived labels tenants and reports read, computed once here."""
    row["api_min"] = api_label(int(row["api_min_major"]), int(row["api_min_minor"]))
    row["api_max"] = api_label(int(row["api_max_major"]), int(row["api_max_minor"]))
    return row


@mutation
def add_version(
    db: Database,
    actor: str,
    code: str,
    listing_code: str,
    semver: str,
    changelog: str,
    api_min: str,
    api_max: str,
) -> Row:
    """Draft a listing version with its compatibility range."""
    code = v.require_code(code, "version code")
    listing = get_listing(db, listing_code)
    if listing["status"] == "retired":
        raise StateError(f"listing {listing_code} is retired; no new versions")
    parts = parse_semver(semver)
    text = semver_text(parts)
    low = parse_api_version(api_min, "minimum api version")
    high = parse_api_version(api_max, "maximum api version")
    if high < low:
        raise ValidationError(
            f"maximum api version {api_label(*high)} is below minimum {api_label(*low)}"
        )
    notes = v.require_text(changelog, "changelog", 2000)
    duplicate = db.query_one(
        "SELECT code FROM addons_listing_versions WHERE listing_id = ? AND semver = ?",
        (listing["id"], text),
    )
    if duplicate:
        raise ConflictError(
            f"listing {listing_code} already has version {text} ({duplicate['code']})"
        )
    approved = db.query(
        "SELECT major, minor, patch, semver FROM addons_listing_versions"
        " WHERE listing_id = ? AND status = 'approved'",
        (listing["id"],),
    )
    for row in approved:
        existing = (int(row["major"]), int(row["minor"]), int(row["patch"]))
        if parts <= existing:
            raise ConflictError(
                f"version {text} is not above approved version {row['semver']};"
                " the catalogue only moves forward"
            )
        if breaking_between(existing, parts) and "breaking" not in notes.lower():
            raise ValidationError(
                f"version {text} breaks compatibility with {row['semver']};"
                " its changelog must say so (the word 'breaking')"
            )
    create_coded(
        db,
        actor,
        "addons_listing_versions",
        "addons_listing_version",
        "listing version",
        {
            "code": code,
            "listing_id": listing["id"],
            "semver": text,
            "major": parts[0],
            "minor": parts[1],
            "patch": parts[2],
            "changelog": notes,
            "api_min_major": low[0],
            "api_min_minor": low[1],
            "api_max_major": high[0],
            "api_max_minor": high[1],
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "listing": listing_code, "semver": text},
    )
    return get_version(db, code)


def get_version(db: Database, code: str) -> Row:
    return _decorate(fetch_coded_row(db, _VERSION_SELECT, code, "listing version"))


def list_versions(
    db: Database,
    listing_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, VERSION_STATUSES)
    listing = v.require_code(listing_code, "listing code") if listing_code else None
    rows = list_select(
        db,
        _VERSION_SELECT,
        "l.code, x.major, x.minor, x.patch",
        limit,
        ("x.status", cleaned),
        ("l.code", listing),
    )
    return [_decorate(row) for row in rows]


def version_parts(row: Row) -> tuple[int, int, int]:
    """The exact semver triple of a stored version row."""
    return int(row["major"]), int(row["minor"]), int(row["patch"])


def version_covers_api(row: Row, api: tuple[int, int]) -> bool:
    """Whether a version's declared range covers an API version."""
    low = (int(row["api_min_major"]), int(row["api_min_minor"]))
    high = (int(row["api_max_major"]), int(row["api_max_minor"]))
    return compat_covers(low, high, api)


def require_installable_version(db: Database, code: str, api: tuple[int, int]) -> Row:
    """An approved version, on a published listing, covering the API.

    Install and upgrade share this guard so the two paths cannot
    drift: what may be newly installed is exactly what an existing
    installation may move to.
    """
    version = get_version(db, code)
    if version["status"] != "approved":
        raise ConflictError(
            f"listing version {code} is {version['status']}; only approved versions install"
        )
    if version["listing_status"] != "published":
        raise ConflictError(
            f"listing {version['listing_code']} is {version['listing_status']}, not published"
        )
    if not version_covers_api(version, api):
        raise ConflictError(
            f"listing version {code} covers API {version['api_min']} to"
            f" {version['api_max']}, not {api_label(*api)}"
        )
    manifest = db.query_one(
        "SELECT status FROM addons_manifests WHERE version_id = ?", (version["id"],)
    )
    if manifest is None or manifest["status"] != "approved":
        raise ConflictError(
            f"listing version {code} has no approved sandbox manifest; it cannot install"
        )
    return version


def newest_approved(db: Database, listing_id: int) -> Row | None:
    """The highest approved version of a listing, if any."""
    row = db.query_one(
        _VERSION_SELECT + " WHERE x.listing_id = ? AND x.status = 'approved'"
        " ORDER BY x.major DESC, x.minor DESC, x.patch DESC LIMIT 1",
        (listing_id,),
    )
    return _decorate(row) if row else None
