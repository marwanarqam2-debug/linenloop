"""Review pipeline, suspension and installations."""

from __future__ import annotations

import pytest

from addons_seed import (
    SECOND,
    approved_version,
    draft_listing,
    installed,
    published_listing,
)
from conftest import ACTOR
from linenloop import (
    addons_installs,
    addons_moderation,
    addons_reviews,
    addons_versions,
)
from linenloop.addons_common import CRITERIA
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def _in_review(db: Database) -> None:
    from addons_seed import declared_manifest

    draft_listing(db)
    declared_manifest(db)
    addons_reviews.submit_review(db, ACTOR, "REV-1", "ADD-ROUTE-V1", "2027-02-01")


def test_review_pipeline_happy_path(db: Database) -> None:
    approved_version(db)
    review = addons_reviews.get_review(db, "REV-1")
    assert review["status"] == "approved"
    assert review["checks_done"] == 8
    assert review["checks_failed"] == 0
    assert review["decided_by"] == SECOND
    version = addons_versions.get_version(db, "ADD-ROUTE-V1")
    assert version["status"] == "approved"
    assert version["submitted_by"] == ACTOR


def test_submitter_cannot_review_or_decide(db: Database) -> None:
    _in_review(db)
    with pytest.raises(ConflictError):
        addons_reviews.start_review(db, ACTOR, "REV-1")
    addons_reviews.start_review(db, SECOND, "REV-1")
    with pytest.raises(ConflictError):
        addons_reviews.record_check(
            db, ACTOR, "REV-1", "security", "pass", "looks fine", "2027-02-03"
        )
    with pytest.raises(ConflictError):
        addons_reviews.decide_review(db, ACTOR, "REV-1", "approved", "2027-02-05")


def test_checklist_gate_blocks_approval(db: Database) -> None:
    _in_review(db)
    addons_reviews.start_review(db, SECOND, "REV-1")
    with pytest.raises(ValidationError):
        addons_reviews.record_check(db, SECOND, "REV-1", "security", "na", "n/a", "2027-02-03")
    for criterion in CRITERIA[:-1]:
        addons_reviews.record_check(
            db, SECOND, "REV-1", criterion, "pass", "evidence", "2027-02-03"
        )
    with pytest.raises(ConflictError):
        addons_reviews.decide_review(db, SECOND, "REV-1", "approved", "2027-02-05")
    addons_reviews.record_check(
        db, SECOND, "REV-1", CRITERIA[-1], "fail", "no alt text", "2027-02-04"
    )
    with pytest.raises(ConflictError):
        addons_reviews.decide_review(db, SECOND, "REV-1", "approved", "2027-02-05")
    with pytest.raises(ValidationError):
        addons_reviews.decide_review(db, SECOND, "REV-1", "rejected", "2027-02-05")
    review = addons_reviews.decide_review(
        db, SECOND, "REV-1", "rejected", "2027-02-05", note="Fix accessibility."
    )
    assert review["status"] == "rejected"
    assert addons_versions.get_version(db, "ADD-ROUTE-V1")["status"] == "rejected"


def test_one_open_review_per_version(db: Database) -> None:
    _in_review(db)
    with pytest.raises(StateError):
        addons_reviews.submit_review(db, ACTOR, "REV-2", "ADD-ROUTE-V1", "2027-02-02")


def test_install_checks_the_whole_chain(db: Database) -> None:
    installed(db)
    install = addons_installs.get_installation(db, "INS-1")
    assert install["semver"] == "1.2.0"
    assert install["api_label"] == "2.1"
    assert install["status"] == "enabled"
    assert install["seats"] == 5
    with pytest.raises(ConflictError):
        addons_installs.add_installation(
            db,
            ACTOR,
            "INS-2",
            "ADD-ROUTE-V1",
            "API-21",
            "TEN-HOSP",
            "north",
            "2027-02-11",
        )
    # API 3.0 is outside the declared 2.0-2.1 range.
    with pytest.raises(ConflictError):
        addons_installs.add_installation(
            db,
            ACTOR,
            "INS-3",
            "ADD-ROUTE-V1",
            "API-30",
            "TEN-OTHER",
            "south",
            "2027-02-11",
        )


def _second_version(db: Database, semver: str, code: str, changelog: str) -> None:
    from linenloop import addons_manifests, addons_permissions

    addons_versions.add_version(db, ACTOR, code, "ADD-ROUTE", semver, changelog, "2.0", "2.1")
    addons_manifests.declare_manifest(db, ACTOR, f"MAN-{code}", code)
    addons_permissions.add_capability(db, ACTOR, f"MAN-{code}", "read_reports")
    addons_permissions.decide_manifest(db, SECOND, f"MAN-{code}", "approved", "2027-03-01")
    addons_reviews.submit_review(db, ACTOR, f"REV-{code}", code, "2027-03-02")
    addons_reviews.start_review(db, SECOND, f"REV-{code}")
    for criterion in CRITERIA:
        addons_reviews.record_check(
            db, SECOND, f"REV-{code}", criterion, "pass", "evidence", "2027-03-03"
        )
    addons_reviews.decide_review(db, SECOND, f"REV-{code}", "approved", "2027-03-04")


def test_upgrade_downgrade_semver_rules(db: Database) -> None:
    installed(db)
    _second_version(db, "1.3.0", "ADD-ROUTE-V2", "Faster optimiser.")
    _second_version(db, "2.0.0", "ADD-ROUTE-V3", "Breaking: new route model.")
    install = addons_installs.change_installation_version(
        db, ACTOR, "INS-1", "ADD-ROUTE-V2", "2027-03-10"
    )
    assert install["semver"] == "1.3.0"
    # Breaking upgrade needs explicit acknowledgement.
    with pytest.raises(ConflictError):
        addons_installs.change_installation_version(
            db, ACTOR, "INS-1", "ADD-ROUTE-V3", "2027-03-11"
        )
    install = addons_installs.change_installation_version(
        db,
        ACTOR,
        "INS-1",
        "ADD-ROUTE-V3",
        "2027-03-11",
        acknowledge_breaking=True,
    )
    assert install["semver"] == "2.0.0"
    # Downgrade across the breaking line is refused outright.
    with pytest.raises(ConflictError):
        addons_installs.change_installation_version(
            db,
            ACTOR,
            "INS-1",
            "ADD-ROUTE-V2",
            "2027-03-12",
            acknowledge_breaking=True,
        )
    with pytest.raises(StateError):
        addons_installs.change_installation_version(
            db, ACTOR, "INS-1", "ADD-ROUTE-V3", "2027-03-12"
        )


def test_breaking_version_changelog_must_say_so(db: Database) -> None:
    published_listing(db)
    with pytest.raises(ValidationError):
        addons_versions.add_version(
            db,
            ACTOR,
            "ADD-ROUTE-V9",
            "ADD-ROUTE",
            "2.0.0",
            "Shiny new model.",
            "2.0",
            "2.1",
        )


def test_suspend_stops_installs_and_reenable(db: Database) -> None:
    installed(db)
    with pytest.raises(ConflictError):
        # Jo approved it; jo cannot also suspend it alone.
        addons_moderation.suspend_version(
            db, SECOND, "ADD-ROUTE-V1", "2027-03-01", "CVE in optimiser."
        )
    version = addons_moderation.suspend_version(
        db, ACTOR, "ADD-ROUTE-V1", "2027-03-01", "CVE in optimiser."
    )
    assert version["status"] == "suspended"
    with pytest.raises(ConflictError):
        addons_installs.add_installation(
            db,
            ACTOR,
            "INS-9",
            "ADD-ROUTE-V1",
            "API-21",
            "TEN-X",
            "east",
            "2027-03-02",
        )
    addons_installs.move_installation(db, ACTOR, "INS-1", "disabled")
    with pytest.raises(ConflictError):
        addons_installs.move_installation(db, ACTOR, "INS-1", "enabled")


def test_uninstall_needs_closed_metering(db: Database) -> None:
    from linenloop import addons_metering

    installed(db)
    addons_metering.record_usage(
        db, ACTOR, "USE-1", "INS-1", "2027-03-01", "2027-03-31", 100, 100, 2
    )
    with pytest.raises(StateError):
        addons_installs.move_installation(db, ACTOR, "INS-1", "uninstalled")
    addons_metering.close_usage(db, ACTOR, "USE-1", "2027-04-01")
    install = addons_installs.move_installation(db, ACTOR, "INS-1", "uninstalled")
    assert install["status"] == "uninstalled"
    with pytest.raises(StateError):
        addons_installs.move_installation(db, ACTOR, "INS-1", "enabled")
