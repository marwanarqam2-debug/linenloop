import pytest

from linenloop.db import Database
from linenloop.errors import ConflictError, StateError
from linenloop.inventory import move_stock, receive_stock, stock_summary
from linenloop.items import add_item
from linenloop.laundry import add_batch_line, advance_batch, create_batch, fail_batch


@pytest.fixture()
def seeded(db: Database) -> Database:
    add_item(db, "sam", "SHT-Q", "Queen sheet", "sheet", 185, 2400, weight_grams=650)
    add_item(
        db,
        "sam",
        "GWN-1",
        "Patient gown",
        "gown",
        140,
        1800,
        weight_grams=300,
        wash_program="thermal_disinfect",
    )
    receive_stock(db, "sam", "SHT-Q", 100)
    move_stock(db, "sam", "SHT-Q", "plant", "wash", 40, reason="collected soiled")
    return db


def test_batch_flow_returns_clean_stock(seeded: Database) -> None:
    create_batch(seeded, "sam", "W-1", "standard", 50000, machine="Washer 2")
    add_batch_line(seeded, "sam", "W-1", "SHT-Q", 40)
    for expected in ("washing", "drying", "finishing", "done"):
        assert advance_batch(seeded, "sam", "W-1")["status"] == expected
    summary = stock_summary(seeded, "SHT-Q")[0]
    assert (summary["plant"], summary["wash"]) == (100, 0)
    with pytest.raises(StateError):
        advance_batch(seeded, "sam", "W-1")


def test_program_and_capacity_rules(seeded: Database) -> None:
    create_batch(seeded, "sam", "W-2", "standard", 10000)
    with pytest.raises(ConflictError):  # wrong program
        add_batch_line(seeded, "sam", "W-2", "GWN-1", 5)
    with pytest.raises(ConflictError):  # 20 x 650g > 10kg
        add_batch_line(seeded, "sam", "W-2", "SHT-Q", 20)


def test_failed_batch_goes_to_repair(seeded: Database) -> None:
    create_batch(seeded, "sam", "W-3", "standard", 50000)
    add_batch_line(seeded, "sam", "W-3", "SHT-Q", 10)
    assert fail_batch(seeded, "sam", "W-3")["status"] == "failed"
    assert stock_summary(seeded, "SHT-Q")[0]["repair"] == 10


def test_batch_state_rules(seeded: Database) -> None:
    from linenloop.errors import ConflictError, StateError
    from linenloop.laundry import advance_batch, create_batch, fail_batch, list_batches

    create_batch(seeded, "sam", "W-EMPTY", "standard", 10_000)
    with pytest.raises(StateError):
        advance_batch(seeded, "sam", "W-EMPTY")
    with pytest.raises(ConflictError):
        create_batch(seeded, "sam", "W-EMPTY", "standard", 10_000)
    assert fail_batch(seeded, "sam", "W-EMPTY")["status"] == "failed"
    with pytest.raises(StateError):
        fail_batch(seeded, "sam", "W-EMPTY")
    assert [b["code"] for b in list_batches(seeded, status="failed")] == ["W-EMPTY"]
