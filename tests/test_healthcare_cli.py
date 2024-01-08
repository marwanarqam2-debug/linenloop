"""Healthcare CLI leaves: exit codes through the real entry point."""

from __future__ import annotations

import json

import pytest

from conftest import Cli


def _seed_hospital(cli: Cli) -> None:
    cli.ok("customer", "add", "--code", "HOSP-1", "--name", "General", "--kind", "hospital")
    cli.ok("site", "add", "--customer", "HOSP-1", "--code", "main", "--name", "Main")
    cli.ok(
        "item",
        "add",
        "--code",
        "GOWN-1",
        "--name",
        "Gown",
        "--category",
        "gown",
        "--rental",
        "3.00",
        "--replacement",
        "50.00",
        "--wash-program",
        "thermal_disinfect",
    )
    cli.ok(
        "item",
        "add",
        "--code",
        "SHT-H",
        "--name",
        "Sheet",
        "--category",
        "sheet",
        "--rental",
        "1.85",
        "--replacement",
        "24.00",
        "--wash-program",
        "thermal_disinfect",
    )


def _protocol(cli: Cli, code: str = "PROTO-ICU", enhanced: bool = False) -> None:
    argv = [
        "healthcare",
        "protocol-create",
        "--code",
        code,
        "--customer",
        "HOSP-1",
        "--site",
        "main",
        "--ward-type",
        "intensive_care",
        "--name",
        "ICU",
        "--program",
        "thermal_disinfect",
        "--beds",
        "24",
        "--change-hours",
        "12",
        "--turnaround-hours",
        "24",
        "--effective-from",
        "2027-01-01",
        "--sterile",
    ]
    if enhanced:
        argv += ["--enhanced", "--barrier", "--surcharge", "0.50"]
    cli.ok(*argv)
    cli.ok(
        "healthcare",
        "protocol-line",
        code,
        "--item",
        "GOWN-1",
        "--quantity-per-day",
        "20",
        "--min-stock",
        "10",
        "--sterile",
    )
    cli.ok(
        "healthcare",
        "protocol-line",
        code,
        "--item",
        "SHT-H",
        "--quantity-per-day",
        "40",
        "--min-stock",
        "20",
    )
    cli.ok("healthcare", "protocol-status", code, "--status", "active")


def _pack_type(cli: Cli) -> None:
    cli.ok(
        "healthcare",
        "pack-type-create",
        "--code",
        "PACK-GOWN",
        "--name",
        "Gown pack",
        "--method",
        "steam",
        "--shelf-life-days",
        "90",
        "--price",
        "25.00",
    )
    cli.ok("healthcare", "pack-type-line", "PACK-GOWN", "--item", "GOWN-1", "--quantity", "2")
    cli.ok("healthcare", "pack-type-status", "PACK-GOWN", "--status", "active")


def _sterile_packs(cli: Cli, codes: list[str], cycle: str = "CYC-1") -> None:
    for code in codes:
        cli.ok(
            "healthcare",
            "pack-assemble",
            "--code",
            code,
            "--pack-type",
            "PACK-GOWN",
            "--assembled-on",
            "2027-01-01",
        )
    cli.ok(
        "healthcare",
        "cycle-create",
        "--code",
        cycle,
        "--method",
        "steam",
        "--steriliser",
        "STER-1",
        "--started-at",
        "2027-01-02T08:00",
        "--packs",
        ",".join(codes),
        "--capacity",
        "50",
    )
    cli.ok(
        "healthcare",
        "cycle-complete",
        cycle,
        "--finished-at",
        "2027-01-02T09:00",
        "--temperature",
        "1340",
        "--pressure",
        "300",
        "--duration",
        "30",
        "--indicator",
        "pass",
        "--cost",
        "10.00",
    )


def test_protocol_and_pack_cli(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    _seed_hospital(cli)
    _protocol(cli)
    cli.ok("healthcare", "protocol-list", "--customer", "HOSP-1")
    cli.ok("healthcare", "protocol-show", "PROTO-ICU")
    # Due audit is a negative answer: exit 1 with rows.
    assert cli("healthcare", "protocol-due", "--as-of", "2027-03-01") == 1
    assert cli("healthcare", "protocol-due", "--as-of", "2027-01-15") == 0
    assert cli("healthcare", "protocol-show", "NOPE") == 2
    _pack_type(cli)
    cli.ok("healthcare", "pack-type-list")
    _sterile_packs(cli, ["SP-1", "SP-2"])
    cli.ok("healthcare", "pack-list", "--status", "sterile")
    cli.ok("healthcare", "cycle-list")
    cli.ok("healthcare", "cycle-show", "CYC-1")
    cli.ok(
        "healthcare",
        "pack-issue",
        "SP-1",
        "--customer",
        "HOSP-1",
        "--site",
        "main",
        "--issued-at",
        "2027-01-10T09:00",
    )
    cli.ok(
        "healthcare", "pack-return", "SP-1", "--returned-at", "2027-01-11T09:00", "--seal-intact"
    )
    # Fractional cents are refused at the money boundary.
    assert (
        cli(
            "healthcare",
            "pack-type-create",
            "--code",
            "PACK-X",
            "--name",
            "X",
            "--method",
            "steam",
            "--shelf-life-days",
            "30",
            "--price",
            "1.005",
        )
        == 2
    )
    capsys.readouterr()
    assert cli("--json", "healthcare", "pack-list", "--status", "sterile") == 0
    rows = json.loads(capsys.readouterr().out)
    assert [row["code"] for row in rows] == ["SP-1", "SP-2"]


def test_compliance_cli_exit_codes(cli: Cli) -> None:
    _seed_hospital(cli)
    _protocol(cli)
    cli.ok(
        "contract",
        "add",
        "--code",
        "C-HOSP",
        "--customer",
        "HOSP-1",
        "--starts",
        "2027-01-01",
        "--site",
        "main",
    )
    cli.ok("contract", "line", "C-HOSP", "--item", "GOWN-1", "--par", "50")
    cli.ok("contract", "activate", "C-HOSP")
    cli.ok("stock", "receive", "--item", "GOWN-1", "--quantity", "4")
    cli.ok(
        "delivery",
        "plan",
        "--code",
        "D-1",
        "--contract",
        "C-HOSP",
        "--on",
        "2027-02-01",
        "--allow-off-day",
    )
    cli.ok("delivery", "line", "D-1", "--item", "GOWN-1", "--kind", "deliver", "--quantity", "4")
    cli.ok("delivery", "pick", "D-1")
    cli.ok("delivery", "dispatch", "D-1")
    cli.ok("delivery", "complete", "D-1")
    # Short of gown minimum and no sheets: fail, exit 1.
    assert (
        cli(
            "healthcare",
            "compliance-run",
            "--code",
            "CHK-1",
            "--protocol",
            "PROTO-ICU",
            "--checked-at",
            "2027-02-02T09:00",
            "--delivery",
            "D-1",
        )
        == 1
    )
    cli.ok("healthcare", "compliance-list", "--result", "fail")
    assert cli("healthcare", "compliance-show", "CHK-1") == 1  # open findings
    assert (
        cli(
            "healthcare",
            "compliance-run",
            "--code",
            "CHK-2",
            "--protocol",
            "PROTO-ICU",
            "--checked-at",
            "2027-02-02T09:00",
        )
        == 2
    )  # no evidence


def test_theatre_and_recall_cli(cli: Cli) -> None:
    _seed_hospital(cli)
    _pack_type(cli)
    _sterile_packs(cli, ["SP-1", "SP-2", "SP-3"])
    cli.ok(
        "healthcare",
        "procedure-create",
        "--code",
        "PROC-1",
        "--name",
        "Ortho",
        "--specialty",
        "orthopaedic",
        "--duration",
        "90",
        "--turnover",
        "30",
    )
    cli.ok("healthcare", "procedure-line", "PROC-1", "--pack-type", "PACK-GOWN", "--quantity", "2")
    cli.ok("healthcare", "procedure-status", "PROC-1", "--status", "active")
    cli.ok("healthcare", "procedure-list")
    cli.ok(
        "healthcare",
        "case-schedule",
        "--code",
        "CASE-1",
        "--customer",
        "HOSP-1",
        "--site",
        "main",
        "--procedure",
        "PROC-1",
        "--scheduled-at",
        "2027-02-10T09:00",
        "--theatre",
        "T1",
        "--case-ref",
        "REF-1",
    )
    assert (
        cli(
            "healthcare",
            "case-schedule",
            "--code",
            "CASE-2",
            "--customer",
            "HOSP-1",
            "--site",
            "main",
            "--procedure",
            "PROC-1",
            "--scheduled-at",
            "2027-02-10T10:00",
            "--theatre",
            "T1",
            "--case-ref",
            "REF-2",
        )
        == 2
    )  # slot conflict
    cli.ok("healthcare", "case-allocate", "CASE-1", "--at", "2027-02-09T09:00")
    cli.ok("healthcare", "case-list", "--status", "scheduled")
    cli.ok("healthcare", "case-show", "CASE-1")
    cli.ok("healthcare", "case-start", "CASE-1", "--started-at", "2027-02-10T09:05")
    cli.ok(
        "healthcare",
        "case-open-pack",
        "CASE-1",
        "--pack",
        "SP-1",
        "--opened-at",
        "2027-02-10T09:20",
    )
    cli.ok("healthcare", "case-complete", "CASE-1", "--completed-at", "2027-02-10T10:35")
    # Recall the remaining pack from the cycle.
    cli.ok(
        "healthcare",
        "recall-create",
        "--code",
        "REC-1",
        "--reason",
        "suspect",
        "--severity",
        "low",
        "--initiated-at",
        "2027-02-11T09:00",
        "--cycle",
        "CYC-1",
    )
    assert cli("healthcare", "recall-show", "REC-1") == 1  # undecided lines
    for pack, disposition in (
        ("SP-1", "confirmed_used"),
        ("SP-2", "returned"),
        ("SP-3", "destroyed"),
    ):
        cli.ok(
            "healthcare",
            "recall-disposition",
            "REC-1",
            "--pack",
            pack,
            "--disposition",
            disposition,
            "--at",
            "2027-02-12T09:00",
        )
    cli.ok("healthcare", "recall-close", "REC-1", "--at", "2027-02-12T10:00")
    assert cli("healthcare", "recall-show", "REC-1") == 0


def test_outbreak_and_quarantine_cli(cli: Cli) -> None:
    _seed_hospital(cli)
    _protocol(cli)
    _protocol(cli, code="PROTO-ICU-E", enhanced=True)
    cli.ok(
        "healthcare",
        "outbreak-declare",
        "--code",
        "OUT-1",
        "--customer",
        "HOSP-1",
        "--site",
        "main",
        "--ward-type",
        "intensive_care",
        "--pathogen",
        "viral",
        "--severity",
        "moderate",
        "--declared-at",
        "2027-02-01T08:00",
        "--enhanced-protocol",
        "PROTO-ICU-E",
        "--min-clearance-days",
        "0",
        "--required-checks",
        "0",
    )
    assert cli("healthcare", "outbreak-list") == 1  # open outbreak
    assert cli("healthcare", "outbreak-show", "OUT-1") == 1  # pending actions
    cli.ok("stock", "receive", "--item", "SHT-H", "--quantity", "50")
    cli.ok(
        "stock",
        "move",
        "--item",
        "SHT-H",
        "--from",
        "plant",
        "--to",
        "customer",
        "--quantity",
        "50",
        "--customer",
        "HOSP-1",
    )
    cli.ok(
        "healthcare",
        "quarantine-create",
        "--code",
        "Q-1",
        "--item",
        "SHT-H",
        "--customer",
        "HOSP-1",
        "--site",
        "main",
        "--quantity",
        "10",
        "--source",
        "customer",
        "--reason",
        "ward held",
        "--at",
        "2027-02-01T12:00",
        "--outbreak",
        "OUT-1",
    )
    assert cli("healthcare", "quarantine-list") == 1  # stock held
    cli.ok(
        "healthcare",
        "quarantine-decide",
        "Q-1",
        "--disposition",
        "released",
        "--at",
        "2027-02-02T09:00",
    )
    assert cli("healthcare", "quarantine-list") == 0
    for kind in ("ward_notification", "quarantine_stock", "extra_collection", "compliance_audit"):
        cli.ok(
            "healthcare",
            "outbreak-action",
            "OUT-1",
            "--kind",
            kind,
            "--decision",
            "done",
            "--at",
            "2027-02-01T18:00",
            "--cost",
            "10.00",
        )
    cli.ok(
        "healthcare", "outbreak-advance", "OUT-1", "--to", "contained", "--at", "2027-02-01T19:00"
    )
    cli.ok(
        "healthcare",
        "outbreak-advance",
        "OUT-1",
        "--to",
        "cleared",
        "--at",
        "2027-02-02T09:00",
        "--note",
        "clear",
    )
    cli.ok(
        "healthcare",
        "outbreak-advance",
        "OUT-1",
        "--to",
        "closed",
        "--at",
        "2027-02-03T09:00",
        "--note",
        "done",
    )
    assert cli("healthcare", "outbreak-list") == 0
    assert (
        cli("healthcare", "outbreak-advance", "OUT-1", "--to", "bogus", "--at", "2027-02-03T09:00")
        == 2
    )


def test_pack_expiry_and_quarantine_cli(cli: Cli) -> None:
    _seed_hospital(cli)
    _pack_type(cli)
    _sterile_packs(cli, ["SP-1"])
    assert cli("healthcare", "pack-expire", "--as-of", "2027-03-01") == 0
    assert cli("healthcare", "pack-expire", "--as-of", "2027-05-01") == 1
    # Expired packs reprocess; quarantine from expired state is refused.
    assert (
        cli("healthcare", "pack-quarantine", "SP-1", "--reason", "x", "--at", "2027-05-01T09:00")
        == 2
    )
    _sterile_packs(cli, ["SP-2"], cycle="CYC-2")
    cli.ok(
        "healthcare", "pack-quarantine", "SP-2", "--reason", "dropped", "--at", "2027-01-05T09:00"
    )
    cli.ok(
        "healthcare", "pack-release", "SP-2", "--disposition", "sterile", "--at", "2027-01-06T09:00"
    )
    assert (
        cli(
            "healthcare",
            "pack-issue",
            "SP-2",
            "--customer",
            "HOSP-1",
            "--issued-at",
            "2027-01-07T09:00",
            actor=None,
        )
        == 2
    )
