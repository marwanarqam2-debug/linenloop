"""Fabric specs: blends, versions, approval windows, coverage."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_item
from linenloop import textile_common as tc
from linenloop import textile_spec_reports as spec_reports
from linenloop import textile_specs as specs
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.items import retire_item
from textile_seed import seed_cloth, seed_item, seed_spec


def test_parse_blend_basis_points() -> None:
    assert tc.parse_blend("cotton=60,polyester=40") == {"cotton": 6000, "polyester": 4000}
    assert tc.parse_blend("cotton=52.5,polyester=47.5") == {"cotton": 5250, "polyester": 4750}
    assert tc.parse_blend("linen=100") == {"linen": 10000}
    assert tc.blend_text({"polyester": 4000, "cotton": 6000}) == "cotton=60,polyester=40"


@pytest.mark.parametrize(
    "blend",
    [
        "cotton=60,polyester=30",  # sums to 90
        "cotton=60,cotton=40",  # duplicate fibre
        "bamboo=100",  # unknown fibre
        "cotton",  # no share
        "cotton=0,polyester=100",  # zero share
        "cotton=33.333,polyester=66.667",  # too many decimals
        "cotton=abc,polyester=40",  # not a number
    ],
)
def test_parse_blend_refuses(blend: str) -> None:
    with pytest.raises(ValidationError) as caught:
        tc.parse_blend(blend)
    assert caught.value.code == "validation"
    assert caught.value.exit_status == 2


def test_parse_finishes_and_chemicals() -> None:
    assert tc.parse_finishes("") == ("none",)
    assert tc.parse_finishes("softener,starch") == ("softener", "starch")
    assert tc.parse_chemicals("alkali=12,detergent=8") == {"alkali": 12, "detergent": 8}
    assert tc.parse_chemicals("") == {}
    with pytest.raises(ValidationError, match="cannot combine"):
        tc.parse_finishes("none,softener")
    with pytest.raises(ValidationError, match="twice"):
        tc.parse_chemicals("alkali=1,alkali=2")
    with pytest.raises(ValidationError, match="at least 1"):
        tc.parse_chemicals("alkali=0")


def test_verdict_and_severity_helpers() -> None:
    assert tc.verdict_for([]) == "pass"
    assert tc.verdict_for(["minor", "minor"]) == "warn"
    assert tc.verdict_for(["minor", "major"]) == "fail"
    assert tc.worst_severity([]) == "none"
    assert tc.worst_severity(["minor", "critical", "major"]) == "critical"
    assert tc.share_bps(1, 3) == 3333
    assert tc.share_bps(5, 0) == 0


def test_add_spec_draft_shape(db: Database) -> None:
    seed_item(db)
    row = seed_spec(db, approve=False)
    assert row["status"] == "draft"
    assert row["version"] == 1
    assert row["item_code"] == "SHT-Q"
    assert row["blend"] == {"cotton": 6000, "polyester": 4000}
    assert row["blend_text"] == "cotton=60,polyester=40"
    assert row["dominant_fibre"] == "cotton"
    assert row["finishes"] == ["sanforised", "softener"]
    assert row["max_temp_c"] == 60
    assert row["chlorine_allowed"] == 0
    assert row["approved_by"] == ""


def test_add_spec_duplicate_code_and_unknown_item(db: Database) -> None:
    seed_cloth(db)
    with pytest.raises(ConflictError, match="already exists"):
        seed_spec(db, approve=False)
    with pytest.raises(NotFoundError) as caught:
        specs.add_spec(db, ACTOR, "SPEC-X", "NOPE", "cotton=100", "plain", 120, "2027-01-01")
    assert caught.value.code == "not_found"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"weave": "chainmail"},
        {"gsm": 10},
        {"gsm": 5000},
        {"thread_count": 2000},
        {"max_temp_c": 120},
        {"ph_min_tenths": 110, "ph_max_tenths": 110},
        {"ph_max_tenths": 150},
        {"mechanical_limit": "brutal"},
        {"max_shrinkage_bps": 5000},
        {"min_colourfastness_tenths": 60},
        {"expected_life_washes": 0},
        {"effective_from": "01/01/2027"},
    ],
)
def test_add_spec_validation(db: Database, kwargs: dict[str, object]) -> None:
    seed_item(db)
    with pytest.raises(ValidationError):
        seed_spec(db, approve=False, **kwargs)  # type: ignore[arg-type]


def test_spec_for_retired_item_refused(db: Database) -> None:
    seed_item(db)
    retire_item(db, ACTOR, "SHT-Q")
    with pytest.raises(StateError, match="retired"):
        seed_spec(db, approve=False)


def test_approve_supersedes_previous(db: Database) -> None:
    seed_cloth(db)
    seed_spec(
        db,
        code="SPEC-2",
        approve=False,
        effective_from="2027-06-01",
        blend="cotton=50,polyester=50",
        gsm=150,
    )
    approved = specs.approve_spec(db, "pat", "SPEC-2", on="2027-05-20")
    assert approved["status"] == "approved"
    assert approved["version"] == 2
    assert approved["approved_by"] == "pat"
    assert approved["approved_on"] == "2027-05-20"
    old = specs.get_spec(db, "SPEC-1")
    assert old["status"] == "superseded"
    assert old["effective_to"] == "2027-05-31"
    assert specs.current_spec(db, "SHT-Q", "2027-03-01")["code"] == "SPEC-1"
    assert specs.current_spec(db, "SHT-Q", "2027-06-01")["code"] == "SPEC-2"


def test_approve_backdated_version_refused(db: Database) -> None:
    seed_cloth(db)
    seed_spec(db, code="SPEC-0", approve=False, effective_from="2026-12-01")
    with pytest.raises(ConflictError, match="not after"):
        specs.approve_spec(db, ACTOR, "SPEC-0")


def test_approve_twice_and_withdraw(db: Database) -> None:
    seed_cloth(db)
    with pytest.raises(StateError, match="already approved"):
        specs.approve_spec(db, ACTOR, "SPEC-1")
    withdrawn = specs.withdraw_spec(db, ACTOR, "SPEC-1")
    assert withdrawn["status"] == "withdrawn"
    with pytest.raises(StateError, match="already withdrawn"):
        specs.withdraw_spec(db, ACTOR, "SPEC-1")
    with pytest.raises(NotFoundError, match="no approved textile spec"):
        specs.current_spec(db, "SHT-Q", "2027-02-01")


def test_current_spec_before_effective_date(db: Database) -> None:
    seed_cloth(db)
    with pytest.raises(NotFoundError):
        specs.current_spec(db, "SHT-Q", "2026-12-31")
    assert specs.current_spec(db, "SHT-Q", "2027-01-01")["code"] == "SPEC-1"


def test_spec_history_and_list_filters(db: Database) -> None:
    seed_cloth(db)
    seed_spec(db, code="SPEC-2", approve=False, effective_from="2027-06-01")
    make_item(db, code="TWL-B", name="Bath towel", category="towel")
    seed_spec(db, code="SPEC-T", item="TWL-B", approve=False, weave="terry", gsm=500)
    history = specs.spec_history(db, "SHT-Q")
    assert [row["code"] for row in history] == ["SPEC-1", "SPEC-2"]
    assert [r["code"] for r in specs.list_specs(db, status="draft")] == ["SPEC-2", "SPEC-T"]
    assert [r["code"] for r in specs.list_specs(db, item_code="TWL-B")] == ["SPEC-T"]
    with pytest.raises(ValidationError, match="status must be one of"):
        specs.list_specs(db, status="pending")


def test_compare_specs(db: Database) -> None:
    seed_cloth(db)
    seed_spec(
        db,
        code="SPEC-2",
        approve=False,
        effective_from="2027-06-01",
        blend="cotton=50,polyester=40,elastane=10",
        gsm=155,
        finishes="sanforised,soil_release",
        expected_life_washes=120,
        max_temp_c=65,
    )
    diff = spec_reports.compare_specs(db, "SPEC-1", "SPEC-2")
    assert diff["same_item"] is True
    assert diff["deltas"]["gsm"] == 15
    assert diff["deltas"]["max_temp_c"] == 5
    assert diff["deltas"]["expected_life_washes"] == 20
    assert diff["fibre_deltas_bps"] == {"cotton": -1000, "elastane": 1000, "polyester": 0}
    assert diff["finishes_added"] == ["soil_release"]
    assert diff["finishes_removed"] == ["softener"]


def test_coverage_and_uncovered(db: Database) -> None:
    seed_cloth(db)
    make_item(db, code="TWL-B", name="Bath towel", category="towel")
    make_item(db, code="NAP-W", name="Napkin", category="napkin")
    seed_spec(db, code="SPEC-N", item="NAP-W", approve=False)
    coverage = spec_reports.spec_coverage(db, "2027-02-01")
    by_item = {row["item_code"]: row["spec_code"] for row in coverage}
    assert by_item == {"NAP-W": None, "SHT-Q": "SPEC-1", "TWL-B": None}
    gaps = spec_reports.uncovered_items(db, "2027-02-01")
    assert [row["item_code"] for row in gaps] == ["NAP-W", "TWL-B"]


def test_spec_audit_trail(db: Database) -> None:
    seed_cloth(db)
    rows = db.query("SELECT action, actor FROM audit_log WHERE entity = 'textile_spec' ORDER BY id")
    assert [(r["action"], r["actor"]) for r in rows] == [
        ("textile.spec_add", ACTOR),
        ("textile.spec_approve", "pat"),
    ]
