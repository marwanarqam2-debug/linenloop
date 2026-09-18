"""API changes: breaking, additive and non-breaking, classified.

Every change to a platform API version is recorded against the
surface it touches -- an endpoint, a field, a webhook -- and
classified. The classification is not free text the author picks
to suit the release notes: removing a surface is breaking,
changing one is breaking, adding one is additive, and deprecating
one is non-breaking today with the break deferred to removal.
A classification that contradicts the kind is refused.

Breaking changes belong in preview versions, where the contract
is still moving. Recording one against a stable or deprecated
API would mean the promise was broken in place, so it is refused
and the work belongs in the next major. Sunset versions accept
no changes at all; the surface is gone. Breaking and deprecation
changes must carry a migration note, because telling tenants
something breaks without telling them what to do instead is only
half a notice.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.addons_api import get_api_version
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, ValidationError
from linenloop.records import create_coded, fetch_coded_row, list_select, stamp

CHANGE_KINDS = ("added", "changed", "removed", "deprecated")
CLASSIFICATIONS = ("breaking", "additive", "non_breaking")
# The one honest classification per kind. ``changed`` is breaking
# because a tenant built against the old behaviour; calling it
# non-breaking is how silent breakage ships.
_KIND_CLASSIFICATION = {
    "added": "additive",
    "changed": "breaking",
    "removed": "breaking",
    "deprecated": "non_breaking",
}
_CHANGE_SELECT = (
    "SELECT x.*, a.code AS api_code, a.major, a.minor, a.status AS api_status"
    " FROM addons_api_changes x JOIN addons_api_versions a ON a.id = x.api_version_id"
)


def classify(kind: str) -> str:
    """The classification a change kind honestly carries."""
    return _KIND_CLASSIFICATION[v.require_choice(kind, CHANGE_KINDS, "change kind")]


@mutation
def add_api_change(
    db: Database,
    actor: str,
    code: str,
    api_code: str,
    kind: str,
    surface: str,
    summary: str,
    recorded_on: str,
    classification: str = "",
    migration_note: str = "",
) -> Row:
    """Record one classified change against an API version."""
    code = v.require_code(code, "change code")
    api = get_api_version(db, api_code)
    cleaned_kind = v.require_choice(kind, CHANGE_KINDS, "change kind")
    honest = _KIND_CLASSIFICATION[cleaned_kind]
    if classification.strip():
        claimed = v.require_choice(classification, CLASSIFICATIONS, "classification")
        if claimed != honest:
            raise ValidationError(
                f"a {cleaned_kind} change is {honest}, not {claimed};"
                " classification follows the kind"
            )
    if api["status"] == "sunset":
        raise ConflictError(f"api version {api_code} is sunset; its surface is closed")
    if honest == "breaking" and api["status"] != "preview":
        raise ConflictError(
            f"breaking changes belong in a preview api version; {api_code} is {api['status']}"
        )
    note = v.optional_text(migration_note, "migration note", 500)
    if (honest == "breaking" or cleaned_kind == "deprecated") and not note:
        raise ValidationError(f"a {cleaned_kind} change needs a migration note for tenants")
    day = v.parse_date(recorded_on, "recorded date")
    if day < date.fromisoformat(str(api["released_on"])):
        raise ValidationError("recorded date must not be before the api release date")
    create_coded(
        db,
        actor,
        "addons_api_changes",
        "addons_api_change",
        "api change",
        {
            "code": code,
            "api_version_id": api["id"],
            "kind": cleaned_kind,
            "classification": honest,
            "surface": v.require_text(surface, "surface", 200),
            "summary": v.require_text(summary, "summary", 500),
            "migration_note": note,
            "recorded_on": day.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "api": api_code, "classification": honest},
    )
    return get_api_change(db, code)


def get_api_change(db: Database, code: str) -> Row:
    row = fetch_coded_row(db, _CHANGE_SELECT, code, "api change")
    row["api_label"] = f"{row['major']}.{row['minor']}"
    return row


def list_api_changes(
    db: Database,
    api_code: str | None = None,
    classification: str | None = None,
    kind: str | None = None,
    limit: int = 500,
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    api = v.require_code(api_code, "api version code") if api_code else None
    cls = (
        v.require_choice(classification, CLASSIFICATIONS, "classification")
        if classification
        else None
    )
    knd = v.require_choice(kind, CHANGE_KINDS, "change kind") if kind else None
    rows = list_select(
        db,
        _CHANGE_SELECT,
        "a.major, a.minor, x.recorded_on, x.code",
        limit,
        ("a.code", api),
        ("x.classification", cls),
        ("x.kind", knd),
    )
    for row in rows:
        row["api_label"] = f"{row['major']}.{row['minor']}"
    return rows


def change_summary(db: Database, api_code: str) -> Row:
    """Counts by classification for one API version, breaking first."""
    api = get_api_version(db, api_code)
    rows = db.query(
        "SELECT classification, COUNT(*) AS n FROM addons_api_changes"
        " WHERE api_version_id = ? GROUP BY classification",
        (api["id"],),
    )
    counts = {str(row["classification"]): int(row["n"]) for row in rows}
    return {
        "api_code": api_code,
        "api_label": api["label"],
        "api_status": api["status"],
        "breaking": counts.get("breaking", 0),
        "additive": counts.get("additive", 0),
        "non_breaking": counts.get("non_breaking", 0),
        "total": sum(counts.values()),
    }
