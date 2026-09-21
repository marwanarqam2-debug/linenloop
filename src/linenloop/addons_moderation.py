"""Moderation: suspending an approved version after publication.

Approval is not forever. A vulnerability, a policy change or a
publisher dispute can make an approved version unsafe to install,
and suspension is the brake: new installations and upgrades onto
the version stop immediately, the approving review is stamped
suspended so the pipeline record shows the whole story, and
existing enabled installations are counted in the audit detail
and named by the exposure report. Suspension does not silently
disable tenants -- it creates a migration list. It is a
second-person act against the approver where one is recorded, so
one person cannot both bless and bury a version without another
pair of eyes. The way back is a fresh review, with a fresh
checklist, in :mod:`linenloop.addons_reviews`.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.addons_versions import get_version
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError
from linenloop.records import audit_row, require_second_person


@mutation
def suspend_version(db: Database, actor: str, version_code: str, on: str, reason: str) -> Row:
    """Suspend an approved version, stopping new installs onto it.

    The approving review is stamped suspended so the pipeline
    record shows the whole story. Existing enabled installations
    are counted in the audit detail: suspension does not silently
    disable tenants, it creates a migration list.
    """
    version = get_version(db, version_code)
    if version["status"] != "approved":
        raise StateError(f"listing version {version_code} is {version['status']}, not approved")
    day = v.parse_date(on, "suspension date")
    text = v.require_text(reason, "suspension reason", 500)
    review = db.query_one(
        "SELECT id, code, decided_by FROM addons_reviews"
        " WHERE version_id = ? AND status = 'approved'"
        " ORDER BY id DESC LIMIT 1",
        (version["id"],),
    )
    if review:
        require_second_person(
            actor, str(review["decided_by"]), f"suspending version {version_code}"
        )
    live = db.query_one(
        "SELECT COUNT(*) AS n FROM addons_installations"
        " WHERE version_id = ? AND status = 'enabled'",
        (version["id"],),
    )
    db.execute(
        "UPDATE addons_listing_versions SET status = 'suspended' WHERE id = ?",
        (version["id"],),
    )
    if review:
        db.execute(
            "UPDATE addons_reviews SET status = 'suspended', decision_note = ? WHERE id = ?",
            (text, review["id"]),
        )
    audit_row(
        db,
        actor,
        "addons_listing_version.suspend",
        "addons_listing_version",
        int(version["id"]),
        {
            "code": version_code,
            "on": day.isoformat(),
            "reason": text,
            "enabled_installs": int(live["n"]) if live else 0,
        },
    )
    return get_version(db, version_code)


def suspended_versions(db: Database, limit: int = 500) -> list[Row]:
    """Suspended versions with the installs still pinned to them.

    The migration list suspension creates: each suspended version,
    why it was suspended where the review recorded it, and how
    many enabled installations must move before the version can
    be forgotten. Ordered by exposure, worst first.
    """
    from linenloop import validation as v

    v.require_int(limit, "limit", 1, 10000)
    return db.query(
        "SELECT ver.code AS version_code, ver.semver,"
        " l.code AS listing_code, l.publisher,"
        " (SELECT r.decision_note FROM addons_reviews r"
        "   WHERE r.version_id = ver.id AND r.status = 'suspended'"
        "   ORDER BY r.id DESC LIMIT 1) AS reason,"
        " (SELECT COUNT(*) FROM addons_installations i"
        "   WHERE i.version_id = ver.id AND i.status = 'enabled')"
        "  AS enabled_installs,"
        " (SELECT COUNT(*) FROM addons_installations i"
        "   WHERE i.version_id = ver.id) AS total_installs"
        " FROM addons_listing_versions ver"
        " JOIN addons_listings l ON l.id = ver.listing_id"
        " WHERE ver.status = 'suspended'"
        " ORDER BY enabled_installs DESC, l.code, ver.semver LIMIT ?",
        (limit,),
    )


@mutation
def suspend_listing(db: Database, actor: str, listing_code: str, reason: str) -> Row:
    """Suspend a published listing with a recorded reason.

    Listing suspension stops new installations while existing ones
    keep running and appear on the exposure report. The status
    move itself is the listings module's guarded transition; this
    wrapper adds the moderation record -- reason and enabled
    install count -- that a bare status flip would not carry.
    """
    from linenloop.addons_listings import get_listing, set_listing_status

    text = v.require_text(reason, "suspension reason", 500)
    listing = get_listing(db, listing_code)
    live = db.query_one(
        "SELECT COUNT(*) AS n FROM addons_installations"
        " WHERE listing_id = ? AND status = 'enabled'",
        (listing["id"],),
    )
    result = set_listing_status(db, actor, listing_code, "suspended")
    audit_row(
        db,
        actor,
        "addons_listing.suspend",
        "addons_listing",
        int(listing["id"]),
        {
            "code": listing_code,
            "reason": text,
            "enabled_installs": int(live["n"]) if live else 0,
        },
    )
    return result
