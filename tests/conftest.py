"""Shared fixtures and factories.

Tests seed through domain functions, never raw inserts, unless the state
is one the domain refuses to create (those call sites say why). Factories
here keep that seeding in one place so a signature change touches one
file instead of every test module.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from linenloop.cli import main
from linenloop.contracts import add_contract, set_contract_line, set_contract_status
from linenloop.customers import add_customer
from linenloop.db import Database, Row
from linenloop.items import add_item

ACTOR = "sam"


@pytest.fixture()
def db() -> Iterator[Database]:
    database = Database(":memory:")
    database.migrate()
    yield database
    database.close()


class Cli:
    """Run the real CLI against a throwaway database file."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def __call__(self, *argv: str, actor: str | None = ACTOR) -> int:
        args = ["--db", str(self.path)]
        if actor:
            args += ["--actor", actor]
        return main([*args, *argv])

    def add_customer(self, code: str = "HTL-01") -> None:
        assert self("customer", "add", "--code", code, "--name", "Harbour", "--kind", "hotel") == 0

    def add_item(self, code: str = "SHT-Q") -> None:
        assert (
            self(
                "item",
                "add",
                "--code",
                code,
                "--name",
                "Sheet",
                "--category",
                "sheet",
                "--rental",
                "1.85",
                "--replacement",
                "24.00",
            )
            == 0
        )


@pytest.fixture()
def cli(tmp_path: Path) -> Cli:
    return Cli(tmp_path / "plant.db")


def make_customer(
    db: Database, code: str = "HTL-01", name: str = "Harbour Hotel", **kwargs: Any
) -> Row:
    return add_customer(db, ACTOR, code, name, kwargs.pop("kind", "hotel"), **kwargs)


def make_item(
    db: Database,
    code: str = "SHT-Q",
    name: str = "Queen sheet",
    rental_cents: int = 185,
    replacement_cents: int = 2400,
    **kwargs: Any,
) -> Row:
    return add_item(
        db,
        ACTOR,
        code,
        name,
        kwargs.pop("category", "sheet"),
        rental_cents,
        replacement_cents,
        **kwargs,
    )


def make_contract(
    db: Database,
    code: str = "C-1",
    customer_code: str = "HTL-01",
    item_code: str | None = "SHT-Q",
    par_level: int = 100,
    activate: bool = True,
    **kwargs: Any,
) -> Row:
    contract = add_contract(db, ACTOR, code, customer_code, "2027-01-01", **kwargs)
    if item_code is not None:
        set_contract_line(db, ACTOR, code, item_code, par_level)
        if activate:
            contract = set_contract_status(db, ACTOR, code, "active")
    return contract
