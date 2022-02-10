import json
from pathlib import Path

import pytest

from linenloop.cli import main


def run(db: Path, *argv: str) -> int:
    return main(["--db", str(db), "--actor", "sam", *argv])


def test_end_to_end_route_and_invoice(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "plant.db"
    assert run(db, "init") == 0
    assert (
        run(
            db,
            "customer",
            "add",
            "--code",
            "HTL-01",
            "--name",
            "Harbour Hotel",
            "--kind",
            "hotel",
            "--credit-limit",
            "1000.00",
        )
        == 0
    )
    assert (
        run(
            db,
            "item",
            "add",
            "--code",
            "SHT-Q",
            "--name",
            "Queen sheet",
            "--category",
            "sheet",
            "--rental",
            "1.85",
            "--replacement",
            "24.00",
            "--weight-grams",
            "650",
        )
        == 0
    )
    assert (
        run(
            db,
            "contract",
            "add",
            "--code",
            "C-100",
            "--customer",
            "HTL-01",
            "--starts",
            "2026-12-01",
            "--weekdays",
            "mon",
        )
        == 0
    )
    assert run(db, "contract", "line", "C-100", "--item", "SHT-Q", "--par", "120") == 0
    assert run(db, "contract", "activate", "C-100") == 0
    assert run(db, "stock", "receive", "--item", "SHT-Q", "--quantity", "200") == 0
    assert (
        run(db, "delivery", "plan", "--code", "D-1", "--contract", "C-100", "--on", "2026-12-28")
        == 0
    )
    assert (
        run(
            db,
            "delivery",
            "line",
            "D-1",
            "--item",
            "SHT-Q",
            "--kind",
            "deliver",
            "--quantity",
            "40",
        )
        == 0
    )
    assert run(db, "delivery", "pick", "D-1") == 0
    assert run(db, "delivery", "dispatch", "D-1") == 0
    assert run(db, "delivery", "complete", "D-1") == 0
    assert (
        run(
            db,
            "invoice",
            "generate",
            "--code",
            "INV-1",
            "--customer",
            "HTL-01",
            "--period-start",
            "2026-12-01",
            "--period-end",
            "2026-12-31",
        )
        == 0
    )
    assert run(db, "invoice", "issue", "INV-1", "--on", "2027-01-01") == 0
    capsys.readouterr()
    assert main(["--db", str(db), "--json", "invoice", "show", "INV-1"]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["total_cents"] == 40 * 185
    assert shown["status"] == "issued"
    # Site has 40 of a 120 par: the shortage report answers negatively.
    assert run(db, "report", "par-shortages") == 1
    assert run(db, "doctor") == 0


def test_exit_codes_for_bad_input(tmp_path: Path) -> None:
    db = tmp_path / "plant.db"
    assert run(db, "customer", "show", "NOPE") == 2
    assert (
        main(["--db", str(db), "customer", "add", "--code", "X1", "--name", "X", "--kind", "hotel"])
        == 2
    )  # no actor


def test_duplicate_actual_quantities_are_refused(tmp_path: Path) -> None:
    db = tmp_path / "plant.db"
    assert run(db, "delivery", "complete", "D-1", "--delivered", "SHT-Q=1,SHT-Q=2") == 2


def test_doctor_text_output_renders_nested_counts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "plant.db"
    assert run(db, "init") == 0
    capsys.readouterr()
    assert run(db, "doctor") == 0
    out = capsys.readouterr().out
    assert "name=integrity  status=ok" in out
    assert "counts:" in out
    assert "customers=0" in out
    assert "{" not in out
