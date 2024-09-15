"""International operations CLI: exit 0 answered, 1 negative, 2 unusable."""

from __future__ import annotations

import json
import sys

import pytest

from conftest import Cli
from intl_seed import full_seed, received_transfer
from linenloop.db import Database


def seed(cli: Cli) -> None:
    db = Database(cli.path)
    db.migrate()
    full_seed(db)
    received_transfer(db)
    db.close()


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_registry_and_tariff_leaves(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    cli.ok("intl", "region-add", "--code", "EMEA", "--name", "EMEA region")
    cli.ok(
        "intl",
        "country-add",
        "--code",
        "UK",
        "--name",
        "United Kingdom",
        "--region",
        "EMEA",
        "--iso2",
        "GB",
        "--currency",
        "GBP",
        "--default-language",
        "en",
        "--timezone",
        "Europe/London",
    )
    out = capsys.readouterr().out
    assert "iso2=GB" in out
    assert cli("intl", "country-list") == 0
    assert "code=UK" in capsys.readouterr().out
    assert cli("intl", "country-show", "UK") == 0
    assert "assignments=0" in capsys.readouterr().out
    # Unknown country and bad timezone are unusable input, exit 2.
    assert cli("intl", "country-show", "NOPE") == 2
    capsys.readouterr()
    assert (
        cli(
            "intl",
            "country-add",
            "--code",
            "FR",
            "--name",
            "France",
            "--region",
            "EMEA",
            "--iso2",
            "FR",
            "--currency",
            "EUR",
            "--default-language",
            "fr",
            "--timezone",
            "Paris/France",
        )
        == 2
    )
    # No actor on a mutation is exit 2, never an anonymous write.
    assert cli("intl", "region-add", "--code", "APAC", "--name", "APAC", actor=None) == 2


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_duty_quote_exit_codes(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    assert (
        cli(
            "intl",
            "duty-quote",
            "--origin-country",
            "UK",
            "--dest-country",
            "EG",
            "--commodity",
            "6302.21",
            "--quantity",
            "100",
            "--unit-value",
            "12.50",
            "--on",
            "2027-02-01",
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "declared_cents=1250.00" in out  # cents render as money in text
    assert "duty_cents=180.00" in out
    # Unpriced reverse lane: negative answer, exit 1.
    assert (
        cli(
            "intl",
            "duty-quote",
            "--origin-country",
            "EG",
            "--dest-country",
            "UK",
            "--commodity",
            "6302.21",
            "--quantity",
            "100",
            "--unit-value",
            "12.50",
            "--on",
            "2027-02-01",
        )
        == 1
    )
    assert "found=False" in capsys.readouterr().out
    # Malformed money is exit 2.
    assert (
        cli(
            "intl",
            "duty-quote",
            "--origin-country",
            "UK",
            "--dest-country",
            "EG",
            "--commodity",
            "6302.21",
            "--quantity",
            "100",
            "--unit-value",
            "12.505",
            "--on",
            "2027-02-01",
        )
        == 2
    )


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_transfer_flow_via_cli(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    db = Database(cli.path)
    db.migrate()
    full_seed(db)
    db.close()
    capsys.readouterr()
    cli.ok(
        "intl",
        "transfer-create",
        "--code",
        "TR-9",
        "--origin-plant",
        "NORTH",
        "--dest-plant",
        "DELTA",
        "--origin-country",
        "UK",
        "--dest-country",
        "EG",
        "--ship-on",
        "2027-02-01",
        "--expected-on",
        "2027-02-10",
    )
    cli.ok(
        "intl",
        "transfer-line-add",
        "TR-9",
        "--item",
        "SHT-Q",
        "--commodity",
        "6302.21",
        "--quantity",
        "100",
        "--unit-value",
        "12.50",
    )
    cli.ok("intl", "transfer-declare", "TR-9", "--on", "2027-01-28")
    out = capsys.readouterr().out
    assert "duty_cents=180.00" in out
    # Dispatch before a filed declaration: exit 2 (state refusal).
    assert cli("intl", "transfer-advance", "TR-9", "--to", "in_transit", "--on", "2027-02-01") == 2
    capsys.readouterr()
    cli.ok("intl", "declaration-create", "--code", "DEC-9", "--transfer", "TR-9")
    cli.ok(
        "intl",
        "declaration-decide",
        "DEC-9",
        "--outcome",
        "filed",
        "--on",
        "2027-01-29",
        "--broker-ref",
        "BRK-9",
    )
    cli.ok("intl", "transfer-advance", "TR-9", "--to", "in_transit", "--on", "2027-02-01")
    assert cli("intl", "transfer-show", "TR-9") == 0
    assert "status=in_transit" in capsys.readouterr().out
    assert cli("intl", "transfer-list", "--status", "in_transit") == 0
    assert "code=TR-9" in capsys.readouterr().out
    assert cli("intl", "declaration-show", "DEC-9") == 0
    assert "matches_transfer=True" in capsys.readouterr().out


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_language_leaves_and_render(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    assert cli("intl", "completeness", "--template", "DN", "--language", "fr") == 0
    assert "complete=True" in capsys.readouterr().out
    assert cli("intl", "completeness", "--template", "DN", "--language", "ar") == 1
    out = capsys.readouterr().out
    assert "missing_keys" in out
    values = json.dumps({"customer": "Harbour Hotel", "date": "2027-02-10", "pieces": 140})
    assert (
        cli("intl", "template-render", "--template", "DN", "--language", "fr", "--values", values)
        == 0
    )
    assert "Bonjour Harbour Hotel" in capsys.readouterr().out
    assert (
        cli("intl", "template-render", "--template", "DN", "--language", "ar", "--values", values)
        == 1
    )
    assert "fallback_keys" in capsys.readouterr().out
    # Bad JSON values are exit 2.
    assert (
        cli(
            "intl",
            "template-render",
            "--template",
            "DN",
            "--language",
            "fr",
            "--values",
            "not json",
        )
        == 2
    )


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_window_leaves_dst(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    assert cli("intl", "window-convert", "WIN-NORTH", "--on", "2027-07-05") == 0
    out = capsys.readouterr().out
    assert "utc_start=2027-07-05T05:00:00Z" in out
    assert "utc_offset_minutes=60" in out
    # Saturday: not scheduled, exit 1.
    assert cli("intl", "window-convert", "WIN-NORTH", "--on", "2027-01-02") == 1
    capsys.readouterr()
    assert cli("intl", "window-conflicts", "--plant", "NORTH", "--on", "2027-01-04") == 0
    assert "clear=True" in capsys.readouterr().out
    assert cli("intl", "window-list", "--plant", "NORTH") == 0
    assert "code=WIN-NORTH" in capsys.readouterr().out


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_overview_and_report_exit_codes(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    # Arabic gap makes the overview a negative answer.
    assert (
        cli(
            "intl",
            "overview",
            "--period-start",
            "2027-02-01",
            "--period-end",
            "2027-02-28",
            "--country",
            "ALL",
        )
        == 1
    )
    out = capsys.readouterr().out
    assert "duty_cents=190.00" in out
    assert "incomplete_languages=1" in out
    assert (
        cli(
            "intl",
            "report-generate",
            "--code",
            "RPT-1",
            "--period-start",
            "2027-02-01",
            "--period-end",
            "2027-02-28",
            "--country",
            "ALL",
        )
        == 1
    )
    capsys.readouterr()
    assert cli("intl", "report-show", "RPT-1") == 1
    assert "reconciled=True" in capsys.readouterr().out
    # Finalise as a different actor succeeds.
    assert cli("intl", "report-finalise", "RPT-1", "--on", "2027-03-05", actor="rue") == 0
    assert "status=finalised" in capsys.readouterr().out


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_json_output_exact(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    assert (
        cli(
            "--json",
            "intl",
            "duty-quote",
            "--origin-country",
            "UK",
            "--dest-country",
            "EG",
            "--commodity",
            "6302.21",
            "--quantity",
            "100",
            "--unit-value",
            "12.50",
            "--on",
            "2027-02-01",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["declared_cents"] == 125000
    assert payload["duty_cents"] == 18000
    assert payload["tariff_code"] == "T-UK-EG-SHEET"
    assert cli("--json", "intl", "transfer-show", "TR-1") == 0
    transfer = json.loads(capsys.readouterr().out)
    assert transfer["status"] == "received"
    assert transfer["duty_cents"] == 19000
    assert len(transfer["lines"]) == 2
    assert cli("--json", "intl", "window-convert", "WIN-DELTA", "--on", "2027-07-05") == 0
    window = json.loads(capsys.readouterr().out)
    assert window["utc_start"] == "2027-07-05T04:00:00Z"
    assert window["utc_offset_minutes"] == 180


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_assignment_and_tariff_lists(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    assert cli("intl", "assignment-list", "--plant", "NORTH") == 0
    assert "code=ASG-NORTH" in capsys.readouterr().out
    assert cli("intl", "tariff-list", "--origin-country", "UK") == 0
    out = capsys.readouterr().out
    assert "code=T-UK-EG-SHEET" in out
    assert "code=T-UK-EG-TOWEL" in out
    # Overlapping assignment via CLI is exit 2.
    assert (
        cli(
            "intl",
            "assignment-add",
            "--code",
            "ASG-X",
            "--plant",
            "NORTH",
            "--country",
            "EG",
            "--role",
            "primary",
            "--timezone",
            "Africa/Cairo",
            "--effective-from",
            "2027-06-01",
        )
        == 2
    )


def test_language_pack_via_cli(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    cli.ok("intl", "language-add", "--code", "fr", "--name", "French", "--native-name", "Francais")
    cli.ok(
        "intl",
        "template-add",
        "--code",
        "DN",
        "--name",
        "Delivery note",
        "--document-kind",
        "delivery_note",
    )
    cli.ok(
        "intl",
        "template-string-add",
        "--template",
        "DN",
        "--key",
        "total",
        "--text",
        "Total pieces: {pieces}.",
    )
    capsys.readouterr()
    assert cli("intl", "completeness", "--template", "DN", "--language", "fr") == 1
    assert "missing_keys" in capsys.readouterr().out
    cli.ok(
        "intl",
        "translation-set",
        "--template",
        "DN",
        "--language",
        "fr",
        "--key",
        "total",
        "--text",
        "Pieces au total : {pieces}.",
        actor="fay",
    )
    # Translator cannot approve their own string via CLI either.
    assert (
        cli(
            "intl",
            "translation-approve",
            "--template",
            "DN",
            "--language",
            "fr",
            "--key",
            "total",
            "--on",
            "2027-01-20",
            actor="fay",
        )
        == 2
    )
    capsys.readouterr()
    cli.ok(
        "intl",
        "translation-approve",
        "--template",
        "DN",
        "--language",
        "fr",
        "--key",
        "total",
        "--on",
        "2027-01-20",
        actor="rue",
    )
    assert cli("intl", "completeness", "--template", "DN", "--language", "fr") == 0
    assert "complete=True" in capsys.readouterr().out


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_window_and_exception_via_cli(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    cli.ok(
        "intl",
        "exception-add",
        "--code",
        "EXC-CLI",
        "--window",
        "WIN-NORTH",
        "--on",
        "2027-01-04",
        "--kind",
        "closed",
        "--reason",
        "public holiday",
    )
    assert cli("intl", "window-convert", "WIN-NORTH", "--on", "2027-01-04") == 1
    assert "closed: public holiday" in capsys.readouterr().out
    # Overlapping same-timezone window via CLI is exit 2.
    assert (
        cli(
            "intl",
            "window-add",
            "--code",
            "WIN-BAD",
            "--plant",
            "NORTH",
            "--country",
            "UK",
            "--weekdays",
            "mon",
            "--local-start",
            "08:00",
            "--local-end",
            "10:00",
            "--timezone",
            "Europe/London",
        )
        == 2
    )


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_commodity_tariff_assignment_via_cli(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    cli.ok(
        "intl",
        "commodity-add",
        "--code",
        "6302.91",
        "--description",
        "Other bed linen",
        "--unit",
        "piece",
    )
    cli.ok(
        "intl",
        "tariff-add",
        "--code",
        "T-OTHER",
        "--origin-country",
        "UK",
        "--dest-country",
        "EG",
        "--commodity",
        "6302.91",
        "--rate-bps",
        "800",
        "--specific",
        "0.10",
        "--minimum",
        "2.00",
        "--effective-from",
        "2027-01-01",
        "--source",
        "operator table",
    )
    out = capsys.readouterr().out
    assert "code=T-OTHER" in out
    assert "rate_bps=800" in out
    cli.ok("intl", "assignment-end", "ASG-DELTA", "--on", "2027-12-31", "--reason", "plant closes")
    assert cli("intl", "assignment-list", "--status", "ended") == 0
    assert "code=ASG-DELTA" in capsys.readouterr().out


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_json_completeness_and_overview(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    assert cli("--json", "intl", "completeness", "--template", "DN", "--language", "ar") == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["complete"] is False
    assert payload["missing_keys"] == ["total"]
    assert payload["unapproved_keys"] == ["greeting"]
    assert (
        cli(
            "--json",
            "intl",
            "overview",
            "--period-start",
            "2027-02-01",
            "--period-end",
            "2027-02-28",
            "--country",
            "ALL",
        )
        == 1
    )
    overview = json.loads(capsys.readouterr().out)
    assert overview["declared_cents"] == 141000
    assert overview["duty_cents"] == 19000
    assert overview["by_country"][0]["country_code"] == "EG"
