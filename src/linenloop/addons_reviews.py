"""The review pipeline: submitted, in review, approved, rejected.

A listing version enters review by submission, is taken up by a
reviewer who is not the submitter, and is judged against a
checklist with evidence. The mandatory criteria -- security,
privacy, sandbox, compatibility -- must pass; the rest must at
least be judged. Approval is second-person against the
submitter, demands a complete checklist with no failures and an
approved sandbox manifest, and stamps the listing's current
version when the listing is already published.

Rejection needs a note the publisher can act on. Suspending an
approved version later lives in :mod:`linenloop.addons_moderation`;
a suspended version returns only through a fresh review here,
never by flipping the status back.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.addons_common import CHILD_TABLES, CRITERIA, MANDATORY_CRITERIA
from linenloop.addons_versions import get_version
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    child_inserter,
    create_coded,
    fetch_coded_row,
    list_select,
    require_second_person,
    stamp,
)

REVIEW_STATUSES = ("submitted", "in_review", "approved", "rejected", "suspended")
VERDICTS = ("pass", "fail", "na")
_REVIEW_SELECT = (
    "SELECT x.*, ver.code AS version_code, ver.semver,"
    " ver.status AS version_status, l.code AS listing_code, l.tier"
    " FROM addons_reviews x"
    " JOIN addons_listing_versions ver ON ver.id = x.version_id"
    " JOIN addons_listings l ON l.id = ver.listing_id"
)
_insert_check = child_inserter(CHILD_TABLES)


def _checks(db: Database, review_id: int) -> list[Row]:
    return db.query(
        "SELECT criterion, verdict, evidence, checked_by, checked_on"
        " FROM addons_review_checks WHERE review_id = ? ORDER BY criterion",
        (review_id,),
    )


def _decorate(db: Database, row: Row) -> Row:
    checks = _checks(db, int(row["id"]))
    row["checks"] = checks
    row["checks_done"] = len(checks)
    row["checks_failed"] = sum(1 for check in checks if check["verdict"] == "fail")
    return row


@mutation
def submit_review(db: Database, actor: str, code: str, version_code: str, on: str) -> Row:
    """Submit a draft or suspended version into review.

    A version may have only one open review: two reviewers racing
    the same submission would split the checklist and the decision.
    A suspended version re-enters here, which is its only way back.
    """
    code = v.require_code(code, "review code")
    version = get_version(db, version_code)
    if version["status"] not in ("draft", "suspended", "rejected"):
        raise StateError(
            f"listing version {version_code} is {version['status']};"
            " only draft, rejected or suspended versions enter review"
        )
    day = v.parse_date(on, "submission date")
    open_review = db.query_one(
        "SELECT code FROM addons_reviews WHERE version_id = ?"
        " AND status IN ('submitted', 'in_review')",
        (version["id"],),
    )
    if open_review:
        raise ConflictError(
            f"listing version {version_code} already has open review {open_review['code']}"
        )
    create_coded(
        db,
        actor,
        "addons_reviews",
        "addons_review",
        "review",
        {
            "code": code,
            "version_id": version["id"],
            "submitted_by": actor,
            "submitted_on": day.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "version": version_code},
    )
    db.execute(
        "UPDATE addons_listing_versions SET status = 'in_review',"
        " submitted_by = ?, submitted_on = ? WHERE id = ?",
        (actor, day.isoformat(), version["id"]),
    )
    return get_review(db, code)


def get_review(db: Database, code: str) -> Row:
    return _decorate(db, fetch_coded_row(db, _REVIEW_SELECT, code, "review"))


def list_reviews(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, REVIEW_STATUSES)
    rows = list_select(db, _REVIEW_SELECT, "x.submitted_on, x.code", limit, ("x.status", cleaned))
    return [_decorate(db, row) for row in rows]


@mutation
def start_review(db: Database, actor: str, code: str) -> Row:
    """Take up a submitted review; the submitter cannot review it."""
    review = get_review(db, code)
    if review["status"] != "submitted":
        raise StateError(f"review {code} is {review['status']}, not submitted")
    require_second_person(actor, str(review["submitted_by"]), f"reviewing {code}")
    db.execute(
        "UPDATE addons_reviews SET status = 'in_review', reviewer = ? WHERE id = ?",
        (actor, review["id"]),
    )
    audit_row(
        db,
        actor,
        "addons_review.start",
        "addons_review",
        int(review["id"]),
        {"code": code},
    )
    return get_review(db, code)


@mutation
def record_check(
    db: Database,
    actor: str,
    code: str,
    criterion: str,
    verdict: str,
    evidence: str,
    on: str,
) -> Row:
    """Judge one checklist criterion with evidence, once.

    Only the named reviewer records checks, so the checklist is
    one person's accountable judgement. A criterion judged once
    cannot be quietly re-judged; changing a verdict means the
    review is rejected and resubmitted with the history intact.
    Mandatory criteria cannot be marked not applicable.
    """
    review = get_review(db, code)
    if review["status"] != "in_review":
        raise StateError(f"review {code} is {review['status']}; checks need in_review")
    if actor.strip().lower() != str(review["reviewer"]).strip().lower():
        raise ConflictError(
            f"review {code} belongs to reviewer {review['reviewer']}; only they record its checks"
        )
    name = v.require_choice(criterion, CRITERIA, "criterion")
    judged = v.require_choice(verdict, VERDICTS, "verdict")
    if name in MANDATORY_CRITERIA and judged == "na":
        raise ValidationError(f"criterion {name} is mandatory and cannot be na")
    day = v.parse_date(on, "check date")
    if day < date.fromisoformat(str(review["submitted_on"])):
        raise ValidationError("check date must not be before the submission date")
    if any(check["criterion"] == name for check in review["checks"]):
        raise ConflictError(f"review {code} already judged criterion {name}")
    _insert_check(
        db,
        "addons_review_checks",
        {
            "review_id": review["id"],
            "criterion": name,
            "verdict": judged,
            "evidence": v.require_text(evidence, "evidence", 500),
            "checked_by": actor,
            "checked_on": day.isoformat(),
        },
    )
    audit_row(
        db,
        actor,
        "addons_review.check",
        "addons_review",
        int(review["id"]),
        {"code": code, "criterion": name, "verdict": judged},
    )
    return get_review(db, code)


def _checklist_gate(review: Row) -> None:
    """Approval needs every criterion judged, mandatory ones passed."""
    judged = {str(check["criterion"]): str(check["verdict"]) for check in review["checks"]}
    missing = [name for name in CRITERIA if name not in judged]
    if missing:
        raise ConflictError(f"review {review['code']} has unjudged criteria: {', '.join(missing)}")
    failed = [name for name, verdict in judged.items() if verdict == "fail"]
    if failed:
        raise ConflictError(
            f"review {review['code']} has failing criteria: {', '.join(sorted(failed))}"
        )
    not_passed = [name for name in MANDATORY_CRITERIA if judged[name] != "pass"]
    if not_passed:
        raise ConflictError(f"mandatory criteria must pass: {', '.join(not_passed)}")


@mutation
def decide_review(
    db: Database, actor: str, code: str, decision: str, on: str, note: str = ""
) -> Row:
    """Approve or reject an in-review version (second person).

    Approval runs the checklist gate and demands an approved
    manifest. Rejection demands a note. Either way the version
    status mirrors the decision in the same transaction, and an
    approval on a published listing advances its current version
    only forward, never back over a newer approved release.
    """
    review = get_review(db, code)
    if review["status"] != "in_review":
        raise StateError(f"review {code} is {review['status']}, not in_review")
    target = v.require_choice(decision, ("approved", "rejected"), "decision")
    day = v.parse_date(on, "decision date")
    if day < date.fromisoformat(str(review["submitted_on"])):
        raise ValidationError("decision date must not be before the submission date")
    require_second_person(actor, str(review["submitted_by"]), f"deciding review {code}")
    text = v.optional_text(note, "decision note", 500)
    if target == "rejected" and not text:
        raise ValidationError("rejecting a review needs a note the publisher can act on")
    version = get_version(db, str(review["version_code"]))
    if target == "approved":
        _checklist_gate(review)
        manifest = db.query_one(
            "SELECT status FROM addons_manifests WHERE version_id = ?",
            (version["id"],),
        )
        if manifest is None or manifest["status"] != "approved":
            raise ConflictError(
                f"listing version {review['version_code']} has no approved"
                " sandbox manifest; approval waits for it"
            )
    db.execute(
        "UPDATE addons_reviews SET status = ?, decided_by = ?, decided_on = ?,"
        " decision_note = ? WHERE id = ?",
        (target, actor, day.isoformat(), text, review["id"]),
    )
    db.execute(
        "UPDATE addons_listing_versions SET status = ? WHERE id = ?",
        (target, version["id"]),
    )
    if target == "approved":
        listing = db.query_one(
            "SELECT id, status, current_version FROM addons_listings WHERE id = ?",
            (version["listing_id"],),
        )
        if listing and listing["status"] == "published":
            current = str(listing["current_version"])
            if not current or tuple(
                int(part) for part in str(version["semver"]).split(".")
            ) > tuple(int(part) for part in current.split(".")):
                db.execute(
                    "UPDATE addons_listings SET current_version = ? WHERE id = ?",
                    (version["semver"], listing["id"]),
                )
    audit_row(
        db,
        actor,
        f"addons_review.{target}",
        "addons_review",
        int(review["id"]),
        {"code": code, "version": review["version_code"], "on": day.isoformat()},
    )
    return get_review(db, code)
