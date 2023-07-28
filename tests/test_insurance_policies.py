"""Corporate insurance policies: terms, renewal, pipeline, cover gaps."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_plant
from linenloop import insurance_policies as pol
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError


def add(db: Database, code: str = "POL-PROP", **kw: object) -> dict[str, object]:
    args: dict[str, object] = {
        "kind": "property",
        "insurer": "Acme Mutual",
        "cover_limit_cents": 500_000_00,
        "premium_cents": 12_000_00,
        "starts_on": "2027-01-01",
        "ends_on": "2027-12-31",
        "excess_cents": 1_000_00,
        "renewal_due_on": "2027-11-01",
    }
    args.update(kw)
    return pol.add_policy(db, ACTOR, code, **args)  # type: ignore[arg-type]


def test_add_policy_defaults(db: Database) -> None:
    make_plant(db)
    policy = add(db, plant_code="NORTH", policy_number="PN-1")
    assert policy["status"] == "draft"
    assert policy["plant_code"] == "NORTH"
    assert policy["cover_limit_cents"] == 500_000_00


def test_policy_terms_validated(db: Database) -> None:
    with pytest.raises(ConflictError, match="excess cannot exceed the cover limit"):
        add(db, excess_cents=600_000_00)
    with pytest.raises(ConflictError, match="end date must be after"):
        add(db, ends_on="2027-01-01")
    with pytest.raises(ConflictError, match="renewal must fall due"):
        add(db, renewal_due_on="2028-01-15")


def test_policy_status_flow(db: Database) -> None:
    add(db)
    assert pol.set_policy_status(db, ACTOR, "POL-PROP", "active")["status"] == "active"
    with pytest.raises(StateError, match="use the renew command"):
        pol.set_policy_status(db, ACTOR, "POL-PROP", "renewed")
    assert [p["code"] for p in pol.list_policies(db, status="active")] == ["POL-PROP"]


def test_renew_creates_successor(db: Database) -> None:
    add(db)
    pol.set_policy_status(db, ACTOR, "POL-PROP", "active")
    renewed = pol.renew_policy(
        db,
        ACTOR,
        "POL-PROP",
        "POL-PROP-28",
        13_200_00,
        "2028-01-01",
        "2028-12-31",
        renewal_due_on="2028-11-01",
        policy_number="PN-2",
    )
    assert renewed["status"] == "active"
    assert renewed["renewed_from_code"] == "POL-PROP"
    assert renewed["cover_limit_cents"] == 500_000_00  # carried over
    assert renewed["premium_cents"] == 13_200_00
    assert pol.get_policy(db, "POL-PROP")["status"] == "renewed"


def test_renew_draft_refused(db: Database) -> None:
    add(db)
    with pytest.raises(StateError, match="cannot be renewed"):
        pol.renew_policy(db, ACTOR, "POL-PROP", "POL-2", 1, "2028-01-01", "2028-12-31")


def test_renewal_pipeline_stages(db: Database) -> None:
    add(db, "POL-A", renewal_due_on="2027-01-10", ends_on="2027-02-01")
    add(db, "POL-B", kind="fleet", renewal_due_on="2027-02-15", ends_on="2027-03-01")
    add(db, "POL-C", kind="liability", renewal_due_on="2027-06-01", ends_on="2027-07-01")
    for code in ("POL-A", "POL-B", "POL-C"):
        pol.set_policy_status(db, ACTOR, code, "active")
    rows = pol.renewal_pipeline(db, "2027-01-20", within_days=60)
    assert [(r["code"], r["stage"], r["days_to_renewal"]) for r in rows] == [
        ("POL-A", "overdue", -10),
        ("POL-B", "due_30", 26),
    ]
    rows = pol.renewal_pipeline(db, "2027-01-20", within_days=365)
    assert (rows[-1]["stage"], rows[-1]["days_to_renewal"]) == ("scheduled", 132)


def test_renewal_pipeline_premium_movement(db: Database) -> None:
    add(db)
    pol.set_policy_status(db, ACTOR, "POL-PROP", "active")
    pol.renew_policy(
        db,
        ACTOR,
        "POL-PROP",
        "POL-PROP-28",
        13_200_00,
        "2028-01-01",
        "2028-12-31",
        renewal_due_on="2028-11-01",
    )
    rows = pol.renewal_pipeline(db, "2028-10-01", within_days=60)
    assert len(rows) == 1
    assert rows[0]["previous_premium_cents"] == 12_000_00
    assert rows[0]["premium_change_percent"] == 10.0


def test_cover_summary_shows_gaps(db: Database) -> None:
    add(db)
    pol.set_policy_status(db, ACTOR, "POL-PROP", "active")
    rows = {row["kind"]: row for row in pol.cover_summary(db, "2027-06-01")}
    assert rows["property"]["policies"] == 1
    assert rows["property"]["cover_limit_cents"] == 500_000_00
    assert rows["property"]["earliest_expiry"] == "2027-12-31"
    assert rows["cyber"]["policies"] == 0
    assert rows["cyber"]["earliest_expiry"] is None
    # Outside the term, property cover disappears too.
    rows = {row["kind"]: row for row in pol.cover_summary(db, "2028-06-01")}
    assert rows["property"]["policies"] == 0
