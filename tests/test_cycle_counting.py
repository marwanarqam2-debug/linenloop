"""ABC classification and the count-approve-adjust workflow."""

from __future__ import annotations

import pytest

from conftest import ACTOR, Cli, make_item, make_plant
from linenloop import cycle_counting, inventory
from linenloop.db import Database
from linenloop.errors import ConflictError


def test_classify_abc_by_cumulative_value() -> None:
    items = cycle_counting.classify_abc({"BIG": 8200, "MID": 1000, "SMALL": 600, "TINY": 200})
    classes = {item.item_code: item.abc_class for item in items}
    assert classes == {"BIG": "A", "MID": "B", "SMALL": "B", "TINY": "C"}
    assert items[0].share_percent == 82.0
    assert all(i.abc_class == "C" for i in cycle_counting.classify_abc({"X": 0}))


@pytest.fixture()
def stocked(db: Database) -> None:
    make_plant(db)
    make_item(db)
    make_item(db, code="TWL-B", name="Bath towel", category="towel")
    inventory.receive_stock(db, ACTOR, "SHT-Q", 200, plant_code="NORTH")
    inventory.receive_stock(db, ACTOR, "TWL-B", 50, plant_code="NORTH")


def test_count_workflow_applies_variances(db: Database, stocked: None) -> None:
    count = cycle_counting.plan_count(db, ACTOR, "CC-1", "2027-01-15", plant_code="NORTH")
    assert count["lines"] == 2
    cycle_counting.record_count(db, "counter", "CC-1", {"SHT-Q": 195})
    with pytest.raises(ConflictError, match="uncounted"):
        cycle_counting.submit_count(db, "counter", "CC-1")
    cycle_counting.record_count(db, "counter", "CC-1", {"TWL-B": 52})
    report = cycle_counting.variance_report(db, "CC-1")
    assert report["variance_pieces"] == -3
    assert report["exact_lines"] == 0
    cycle_counting.submit_count(db, "counter", "CC-1")
    with pytest.raises(ConflictError, match="second person"):
        cycle_counting.approve_count(db, "counter", "CC-1")
    approved = cycle_counting.approve_count(db, "pat", "CC-1")
    assert approved["status"] == "approved"
    assert inventory.pool_balance(db, "SHT-Q", "plant", plant_code="NORTH") == 195
    assert inventory.pool_balance(db, "TWL-B", "plant", plant_code="NORTH") == 52


def test_abc_classes_from_movements(db: Database, stocked: None) -> None:
    rows = {row["item_code"]: row for row in cycle_counting.abc_classes(db)}
    assert rows["SHT-Q"]["annual_value_cents"] == 200 * 2400
    assert rows["SHT-Q"]["abc_class"] == "A"
    assert rows["SHT-Q"]["count_frequency_days"] == 30
    with pytest.raises(ConflictError, match="no stock lines"):
        cycle_counting.plan_count(
            db, ACTOR, "CC-9", "2027-01-15", plant_code="NORTH", abc_class="C"
        )


def test_count_and_valuation_cli(cli: Cli) -> None:
    cli.ok("plant", "add", "--code", "NORTH", "--name", "North")
    cli.add_item()
    cli.ok("stock", "receive", "--item", "SHT-Q", "--quantity", "100", "--plant", "NORTH")
    cli.ok("count", "abc")
    cli.ok("count", "plan", "--code", "CC-1", "--on", "2027-01-15", "--plant", "NORTH")
    cli.ok("count", "record", "CC-1", "--counted", "SHT-Q=98", actor="counter")
    cli.ok("count", "variance", "CC-1")
    cli.ok("count", "submit", "CC-1", actor="counter")
    assert cli("count", "approve", "CC-1", actor="counter") == 2
    cli.ok("count", "approve", "CC-1", actor="pat")
    cli.ok("valuation", "linen", "--plant", "NORTH")
    cli.ok("valuation", "totals", "--plant", "NORTH")
