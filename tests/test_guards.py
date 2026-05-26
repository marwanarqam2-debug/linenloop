"""Guard tests: listing completeness, transaction atomicity, layering."""

from __future__ import annotations

import ast
import os
import pathlib
import subprocess
import sys

import pytest

from conftest import Cli, make_contract, make_customer, make_item
from linenloop.customers import add_customer, list_customers
from linenloop.db import Database
from linenloop.deliveries import (
    add_delivery_line,
    complete_delivery,
    dispatch_delivery,
    get_delivery,
    pick_delivery,
    plan_delivery,
)
from linenloop.inventory import receive_stock, stock_summary
from linenloop.items import list_items

ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_listing_past_default_page_size_is_explicit(db: Database) -> None:
    for index in range(600):
        make_item(db, code=f"ITM-{index:04d}", name=f"Item {index}")
    assert len(list_items(db)) == 500  # documented default page
    assert len(list_items(db, limit=10_000)) == 600  # nothing silently lost
    codes = [row["code"] for row in list_items(db, limit=10_000)]
    assert codes == sorted(codes)


def test_cli_listing_limit_reaches_everything(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    # Seed through the domain into the CLI's database file in one
    # transaction: 520 CLI invocations would test startup, not listing.
    seed = Database(cli.path)
    seed.migrate()
    with seed.write():
        for index in range(520):
            add_customer(seed, "sam", f"C{index:04d}", f"Customer {index}", "hotel")
    seed.close()
    assert cli("--json", "customer", "list", "--limit", "10000") == 0
    import json

    assert len(json.loads(capsys.readouterr().out)) == 520


def test_failed_audit_rolls_back_whole_mutation(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    def explode(*args: object, **kwargs: object) -> None:
        raise RuntimeError("audit store unavailable")

    monkeypatch.setattr(Database, "audit", explode)
    with pytest.raises(RuntimeError):
        add_customer(db, "sam", "HTL-01", "Harbour Hotel", "hotel")
    monkeypatch.undo()
    assert list_customers(db) == []


def test_crash_mid_delivery_completion_rolls_back_stock(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_customer(db)
    make_item(db, weight_grams=650)
    make_contract(db)
    receive_stock(db, "sam", "SHT-Q", 100)
    plan_delivery(db, "sam", "D-1", "C-1", "2027-02-01")
    add_delivery_line(db, "sam", "D-1", "SHT-Q", "deliver", 60)
    pick_delivery(db, "sam", "D-1")
    dispatch_delivery(db, "sam", "D-1")
    before = stock_summary(db, "SHT-Q")[0]

    calls = {"count": 0}
    original_audit = Database.audit

    def flaky_audit(self: Database, *args: object, **kwargs: object) -> None:
        calls["count"] += 1
        if calls["count"] >= 2:
            raise RuntimeError("crash mid-completion")
        original_audit(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Database, "audit", flaky_audit)
    with pytest.raises(RuntimeError):
        complete_delivery(db, "sam", "D-1")
    monkeypatch.undo()
    after = stock_summary(db, "SHT-Q")[0]
    assert after["transit"] == before["transit"] == 60
    assert after["customer"] == 0
    assert get_delivery(db, "D-1")["status"] == "dispatched"


def test_module_entry_point_runs() -> None:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    result = subprocess.run(
        [sys.executable, "-m", "linenloop", "--version"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0
    assert result.stdout.startswith("linenloop ")


def test_domain_never_imports_cli_or_prints() -> None:
    """Layering guard: rules stay testable without a terminal."""
    offenders: list[str] = []
    for path in sorted((ROOT / "src" / "linenloop").rglob("*.py")):
        if "cli" in path.parts or path.name == "__main__.py":
            continue  # the entry point exists to import the CLI
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            module = node.module or "" if isinstance(node, ast.ImportFrom) else ""
            if module == "linenloop.cli" or module.startswith("linenloop.cli."):
                offenders.append(f"{path.name}: imports {node.module}")
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "print"
            ):
                offenders.append(f"{path.name}:{node.lineno}: print() in domain")
    assert offenders == []


def test_mutations_go_through_the_write_choke_point(db: Database) -> None:
    """Actor + transaction invariants live in one decorator, not per function."""
    import inspect

    from linenloop import customers, plants, transfers
    from linenloop.errors import ValidationError

    for fn in (customers.add_customer, plants.add_plant, transfers.create_transfer):
        assert hasattr(fn, "__wrapped__"), fn.__name__
    with pytest.raises(ValidationError, match="actor is required"):
        plants.add_plant(db, "  ", "NORTH", "North")
    assert inspect.signature(customers.add_customer).parameters["actor"].annotation == "str"
