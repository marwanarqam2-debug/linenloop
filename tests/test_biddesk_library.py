"""Library blocks, versions, approval, expiry and usage."""

from __future__ import annotations

import pytest

from biddesk_seed import SECOND, approved_block, biddesk_world
from conftest import ACTOR
from linenloop import biddesk_blocks, biddesk_library
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_block_version_approval_supersedes(db: Database) -> None:
    approved_block(db)
    block = biddesk_blocks.get_block(db, "BLK-QUAL")
    assert block["status"] == "approved" and block["current_version"] == 1
    assert block["expires_on"] == "2027-12-01"
    biddesk_library.add_version(
        db,
        ACTOR,
        "BLK-QUAL-V2",
        "BLK-QUAL",
        "Revised quality answer text here.",
        "2027-09-01",
        "2028-03-01",
    )
    version = biddesk_library.approve_version(db, SECOND, "BLK-QUAL-V2", "2027-05-01")
    assert version["version_no"] == 2 and version["word_count"] == 5
    assert biddesk_library.get_version(db, "BLK-QUAL-V1")["status"] == "superseded"
    detail = biddesk_blocks.block_detail(db, "BLK-QUAL")
    assert detail["current_version"] == 2 and len(detail["versions"]) == 2


def test_author_cannot_approve_or_reject_own_version(db: Database) -> None:
    biddesk_blocks.add_block(db, ACTOR, "BLK-CAP", "Capability", "capability", "BID-TEAM")
    biddesk_library.add_version(
        db,
        ACTOR,
        "BLK-CAP-V1",
        "BLK-CAP",
        "Two plants, forty routes.",
        "2027-06-01",
        "2027-12-01",
    )
    with pytest.raises(ConflictError, match="second person"):
        biddesk_library.approve_version(db, ACTOR, "BLK-CAP-V1", "2027-01-10")
    with pytest.raises(ConflictError, match="second person"):
        biddesk_library.reject_version(db, " SAM ", "BLK-CAP-V1", "thin")
    rejected = biddesk_library.reject_version(db, SECOND, "BLK-CAP-V1", "needs numbers")
    assert rejected["status"] == "rejected"
    with pytest.raises(StateError, match="not draft"):
        biddesk_library.approve_version(db, SECOND, "BLK-CAP-V1", "2027-01-11")


def test_expired_version_cannot_be_approved(db: Database) -> None:
    biddesk_blocks.add_block(db, ACTOR, "BLK-OLD", "Old certs", "compliance", "BID-TEAM")
    biddesk_library.add_version(
        db,
        ACTOR,
        "BLK-OLD-V1",
        "BLK-OLD",
        "Certificate summary.",
        "2027-01-01",
        "2027-02-01",
    )
    with pytest.raises(ConflictError, match="expired"):
        biddesk_library.approve_version(db, SECOND, "BLK-OLD-V1", "2027-02-01")


def test_version_dates_and_block_terms_validated(db: Database) -> None:
    with pytest.raises(ValidationError, match="category"):
        biddesk_blocks.add_block(db, ACTOR, "BLK-X", "X", "marketing", "BID-TEAM")
    biddesk_blocks.add_block(db, ACTOR, "BLK-X", "X", "quality", "BID-TEAM")
    with pytest.raises(ValidationError, match="before expiry"):
        biddesk_library.add_version(
            db, ACTOR, "BLK-X-V1", "BLK-X", "Text.", "2027-12-01", "2027-12-01"
        )
    with pytest.raises(ValidationError, match="must not be blank"):
        biddesk_library.add_version(
            db, ACTOR, "BLK-X-V1", "BLK-X", "  ", "2027-06-01", "2027-12-01"
        )


def test_usage_records_provenance_and_refuses_stale(db: Database) -> None:
    biddesk_world(db)
    usage = biddesk_library.record_usage(
        db, ACTOR, "BLK-QUAL-V1", "OPP-1", "Quality section", "2027-02-01"
    )
    assert usage["block_code"] == "BLK-QUAL"
    assert usage["opportunity_code"] == "OPP-1"
    with pytest.raises(ConflictError, match="already used"):
        biddesk_library.record_usage(
            db, ACTOR, "BLK-QUAL-V1", "OPP-1", "Quality section", "2027-02-02"
        )
    with pytest.raises(ConflictError, match="expired"):
        biddesk_library.record_usage(
            db, ACTOR, "BLK-QUAL-V1", "OPP-1", "Late section", "2027-12-01"
        )
    rows = biddesk_library.list_usage(db, block_code="BLK-QUAL")
    assert len(rows) == 1 and rows[0]["section"] == "Quality section"


def test_usage_sector_scope_enforced(db: Database) -> None:
    biddesk_world(db)
    from linenloop import biddesk_opportunities

    biddesk_opportunities.add_opportunity(
        db,
        ACTOR,
        "OPP-HOTEL",
        "Hotel linen",
        "BUYER-HOTEL",
        "hospitality",
        5_000_000,
        24,
        "2027-04-01",
        "2027-01-05",
        "BID-TEAM",
        3000,
    )
    biddesk_opportunities.move_opportunity(db, ACTOR, "OPP-HOTEL", "qualifying")
    with pytest.raises(StateError, match="writing"):
        biddesk_library.record_usage(db, ACTOR, "BLK-QUAL-V1", "OPP-HOTEL", "Quality", "2027-02-01")


def test_expiring_blocks_window_and_retire_guard(db: Database) -> None:
    approved_block(db)
    rows = biddesk_blocks.expiring_blocks(db, "2027-05-15", 30)
    assert len(rows) == 1 and rows[0]["due_kind"] == "review"
    assert rows[0]["days_left"] == 17 and not rows[0]["expired"]
    rows = biddesk_blocks.expiring_blocks(db, "2027-12-05", 30)
    assert rows[0]["expired"] and rows[0]["days_left"] < 0
    retired = biddesk_blocks.set_block_status(db, ACTOR, "BLK-QUAL", "retired")
    assert retired["status"] == "retired"
    with pytest.raises(StateError, match="only by approving"):
        biddesk_blocks.set_block_status(db, ACTOR, "BLK-QUAL", "approved")
    back = biddesk_blocks.set_block_status(db, ACTOR, "BLK-QUAL", "draft")
    assert back["status"] == "draft"

    assert [r["code"] for r in biddesk_blocks.list_blocks(db, status="draft")] == ["BLK-QUAL"]
    assert biddesk_blocks.list_blocks(db, category="pricing") == []
    versions = biddesk_library.list_versions(db, block_code="BLK-QUAL")
    assert [r["code"] for r in versions] == ["BLK-QUAL-V1"]
