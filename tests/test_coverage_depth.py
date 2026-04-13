"""Depth tests: HTTP adapter, interchange parsers, resilience, config shape."""

from __future__ import annotations

import csv
import http.client
import io
import json
import runpy
import sys
import threading
import zlib
from pathlib import Path
from typing import Any

import pytest

from conftest import ACTOR, make_contract, make_customer, make_item
from linenloop import api_server, backup_drills, edi, resilience_checks
from linenloop import csv_interchange as csvx
from linenloop.config_document import validate_config_document
from linenloop.db import Database
from linenloop.errors import EnvironmentError_, PartialError, ValidationError
from linenloop.portability import backup_database


def test_entry_point_and_http_round_trip(
    tmp_path: Path, db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "argv", ["linenloop", "--help"])
    with pytest.raises(SystemExit) as exit_info:
        runpy.run_module("linenloop", run_name="__main__")
    assert exit_info.value.code == 0
    # A well-formed JSON body reaches dispatch: auth (401), not body, refuses.
    status, headers, body = api_server.handle_request(
        db,
        "POST",
        "/deliveries/D-1/pick",
        {"Content-Type": "application/json; charset=utf-8"},
        b'{"note": "dock"}',
    )
    assert status == 401 and headers["X-Request-Id"]
    assert json.loads(body)["error"]["code"] == "unauthenticated"
    server = api_server.make_server(tmp_path / "api.db", "127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        for method, expected in [
            ("GET", 200),
            ("POST", 405),
            ("PUT", 405),
            ("PATCH", 405),
            ("DELETE", 405),
        ]:
            conn = http.client.HTTPConnection(
                "127.0.0.1", int(server.server_address[1]), timeout=60
            )
            body = b"{}" if method in ("POST", "PUT", "PATCH") else None
            conn.request(
                method,
                "/health",
                body=body,
                headers={"Content-Type": "application/json", "X-Request-Id": f"r-{method}"},
            )
            response = conn.getresponse()
            payload = json.loads(response.read())
            assert response.status == expected, method
            assert response.getheader("X-Request-Id") == f"r-{method}"
            assert response.getheader("Content-Type") == "application/json"
            if method == "GET":
                assert payload["data"]["status"] == "ok"
                assert payload["data"]["schema_version"] > 0
            else:
                assert payload["error"]["code"] == "method_not_allowed"
            conn.close()
    finally:
        api_server.shutdown_server(server)
        thread.join(timeout=10)
    assert not thread.is_alive()


def _interchange(**overrides: Any) -> edi.Interchange:
    header: dict[str, Any] = {
        "code": "INV-1",
        "customer_code": "HTL-01",
        "period_start": "2027-02-01",
        "period_end": "2027-02-28",
        "subtotal_cents": 1850,
        "tax_cents": 0,
        "total_cents": 1850,
        "due_on": None,
    }
    header.update(overrides)
    line = {"description": "Sheets", "quantity": 10, "unit_cents": 185, "amount_cents": 1850}
    return edi.Interchange(
        "LINENLOOP", "HOTEL-GROUP", "2027-03-01", 7, [edi.Document("invoice", header, [line])]
    )


def _retrailer(lines: list[str], count: int | None = None, total: int = 1850) -> str:
    body = "\n".join(lines) + "\n"
    checksum = f"{zlib.crc32(body.encode()) & 0xFFFFFFFF:08x}"
    n = len(lines) + 1 if count is None else count
    return body + f"TRL{n:09d}{total:015d}{checksum}\n"


def test_edi_round_trip_and_writer_refusals() -> None:
    text = edi.render_interchange(_interchange())
    assert "00000000" in text  # due_on None encodes as the zero date
    parsed = edi.parse_interchange(text)
    assert (parsed.sender, parsed.control, parsed.control_total_cents) == ("LINENLOOP", 7, 1850)
    assert parsed.documents[0].header["due_on"] is None
    for overrides, message in [
        ({"customer_code": "HTL\n01"}, "line break"),
        ({"period_start": "01/02/2027"}, "not an ISO date"),
        ({"total_cents": 10**12}, "exceeds the 12-digit field"),
    ]:
        with pytest.raises(ValidationError, match=message):
            edi.render_interchange(_interchange(**overrides))
    broken = _interchange()
    del broken.documents[0].header["due_on"]
    with pytest.raises(ValidationError, match="missing field due_on"):
        edi.render_interchange(broken)
    with pytest.raises(ValidationError, match="at least one document"):
        edi.render_interchange(edi.Interchange("A", "B", "2027-03-01", 1, []))
    odd = _interchange()
    odd.documents[0].kind = "credit_note"
    with pytest.raises(ValidationError, match="unknown document kind"):
        edi.render_interchange(odd)


@pytest.mark.parametrize("index", range(10))
def test_edi_parser_refusals(index: int) -> None:
    lines = edi.render_interchange(_interchange()).splitlines()
    inv = lines[1]
    cases = [
        (lines[0] + "\n" + lines[-1] + "\n", "needs HDR"),
        (_retrailer([lines[1], lines[2]]), "must start with HDR"),
        (_retrailer([lines[0], "ZZZ" + "x" * 40, lines[1]]), "unknown segment tag"),
        (_retrailer([lines[0], lines[1][:-3]]), "characters, expected"),
        (_retrailer(lines[:-1], count=99), "segment count mismatch"),
        (_retrailer(lines[:-1], total=9999), "control total mismatch"),
        (_retrailer([lines[0], lines[2]]), "without a preceding document"),
        (_retrailer([lines[0], lines[0], lines[1]]), "unexpected HDR segment"),
        (_retrailer([lines[0], inv[:43] + "20271340" + inv[51:], lines[2]]), "not a valid date"),
        (
            _retrailer([lines[0], inv[:59] + "00000000185x" + inv[71:], lines[2]]),
            "zero-padded digits",
        ),
    ]
    text, message = cases[index]
    with pytest.raises(ValidationError, match=message):
        edi.parse_interchange(text)


@pytest.mark.parametrize("index", range(5))
def test_csv_parse_refusals(index: int) -> None:
    cases: list[tuple[str, type[Exception], str]] = [
        ("\n\n", ValidationError, "CSV is empty"),
        ("code,name,kind,code\nA,B,hotel,A\n", ValidationError, "duplicate columns"),
        ("code,name,kind\nA,B\n", PartialError, "row 2: 2 fields"),
        ("code,name,kind\n,B,hotel\n", PartialError, "code is required"),
        (
            "code,name,kind,payment_terms_days\nA,B,hotel,soon\n",
            PartialError,
            "must be a whole number",
        ),
    ]
    text, error, message = cases[index]
    with pytest.raises(error, match=message):
        csvx.parse_csv_text("customers", text)


def test_csv_null_export_and_file_errors(db: Database, tmp_path: Path) -> None:
    make_customer(db)
    make_item(db)
    make_contract(db)  # no site/plant: optional joins export as empty cells
    exported = csvx.export_csv(db, "contracts")
    assert "None" not in exported
    assert list(csv.reader(io.StringIO(exported)))[1][6] == ""  # site_code
    with pytest.raises(EnvironmentError_, match="cannot read CSV file"):
        csvx.read_csv_file("customers", tmp_path / "absent.csv")
    with pytest.raises(EnvironmentError_, match="cannot write CSV export"):
        csvx.write_csv_export(db, "customers", tmp_path / "no-dir" / "out.csv")
    rows = csvx.parse_csv_text("plants", "code,name,is_default\nN,North,no\nS,South,yes\n")
    assert [row["is_default"] for row in rows] == [False, True]
    with pytest.raises(PartialError, match="must be true or false"):
        csvx.parse_csv_text("plants", "code,name,is_default\nN,North,perhaps\n")
    written = csvx.write_csv_export(db, "customers", tmp_path / "out.csv")
    assert written.read_text(encoding="utf-8").startswith("code,name,kind,")


def test_checks_warn_when_registries_absent() -> None:
    bare = Database(":memory:")  # unmigrated: no registry tables yet
    try:
        for check in (
            resilience_checks.backup_freshness_check(bare),
            resilience_checks.drill_recency_check(bare),
            resilience_checks.maintenance_recency_check(bare),
            resilience_checks.benchmark_regression_check(bare),
        ):
            assert check["status"] == "warn" and "not present yet" in check["detail"]
    finally:
        bare.close()


def test_export_drift_names_missing_table_and_column(db: Database) -> None:
    # A schema that dropped what the export spec promises: a state the
    # domain itself refuses to create, made directly.
    db.execute("ALTER TABLE customers DROP COLUMN phone")
    db.execute("DROP TABLE audit_log")
    drift = resilience_checks.export_drift(db)
    assert drift["ok"] is False and drift["missing_tables"] == ["audit_log"]
    assert drift["column_drift"] == [{"table": "customers", "missing_columns": ["phone"]}]
    check = resilience_checks.export_drift_check(db)
    assert check["status"] == "fail"
    assert "exported but absent: audit_log" in check["detail"]
    assert "customers.phone" in check["detail"]


def test_backup_and_drill_recency_branches(file_db: Database, tmp_path: Path) -> None:
    path = backup_database(file_db, tmp_path / "backup.db")
    backup_drills.register_backup(
        file_db, ACTOR, "BK-OLD", "backup", str(path), created_at="2026-01-01T00:00:00+00:00"
    )
    stale = resilience_checks.backup_freshness_check(file_db, max_age_days=0)
    assert stale["status"] == "fail" and "BK-OLD" in stale["detail"]
    fresh = resilience_checks.backup_freshness_check(file_db, max_age_days=3650)
    assert fresh["status"] == "ok" and "BK-OLD" in fresh["detail"]
    # run_drill stamps now; an aged pass is inserted as an old DB holds it.
    file_db.execute(
        "INSERT INTO drill_runs (code, backup_code, ran_at, actor, result)"
        " VALUES ('DR-OLD', 'BK-OLD', '2026-01-02T00:00:00+00:00', ?, 'pass')",
        (ACTOR,),
    )
    overdue = resilience_checks.drill_recency_check(file_db, max_age_days=30)
    assert overdue["status"] == "warn" and "DR-OLD" in overdue["detail"]
    current = resilience_checks.drill_recency_check(file_db, max_age_days=3650)
    assert current["status"] == "ok" and "DR-OLD" in current["detail"]


_BASE = dict(
    format="linenloop-config",
    version=1,
    tenant=None,
    prune=False,
    config=[],
    flags=[],
    rate_cards=[],
)
_FLAG = dict(
    code="new-flow",
    name="New flow",
    description="",
    base_enabled=True,
    rollout_percent=25,
    status="active",
    overrides={},
)
_CARD = dict(
    code="STD-2027",
    name="Standard 2027",
    status="active",
    lines=[{"item": "SHT-Q", "min_quantity": 1, "rental_cents": 185}],
)


@pytest.mark.parametrize(
    "document,message",
    [
        ([], "must be a JSON object"),
        ({**_BASE, "config": {}}, "config must be a list"),
        ({**_BASE, "config": ["x"]}, "config entry must be a JSON object"),
        ({**_BASE, "config": [{"key": "k", "scope": "global", "value": 3}]}, "must be text"),
        ({**_BASE, "flags": {}}, "flags must be a list"),
        ({**_BASE, "flags": ["x"]}, "flag entry must be a JSON object"),
        ({**_BASE, "flags": [{**_FLAG, "rollout_percent": "25"}]}, "whole number"),
        ({**_BASE, "flags": [{**_FLAG, "overrides": ["ACME"]}]}, "overrides must be"),
        ({**_BASE, "rate_cards": {}}, "rate_cards must be a list"),
        ({**_BASE, "rate_cards": ["x"]}, "rate card entry must be a JSON object"),
        ({**_BASE, "rate_cards": [_CARD, _CARD]}, "twice"),
        ({**_BASE, "rate_cards": [{**_CARD, "lines": {}}]}, "lines must be a list"),
        ({**_BASE, "rate_cards": [{**_CARD, "lines": ["x"]}]}, "line must be a JSON object"),
        (
            {
                **_BASE,
                "rate_cards": [
                    {
                        **_CARD,
                        "lines": [{"item": "SHT-Q", "min_quantity": "1", "rental_cents": 185}],
                    }
                ],
            },
            "min_quantity must be whole",
        ),
    ],
)
def test_config_document_refusals(document: Any, message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        validate_config_document(document)
