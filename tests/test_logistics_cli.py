"""Logistics CLI groups end to end, including exit-1 reports.

Commands are written as single strings and split, because eight
groups of flag-heavy commands as argv tuples would bury the sequence
being tested under formatting.
"""

from __future__ import annotations

from conftest import Cli


def ok(cli: Cli, line: str) -> None:
    cli.ok(*line.split())


def status(cli: Cli, line: str) -> int:
    return cli(*line.split())


def seed(cli: Cli) -> None:
    ok(cli, "plant add --code NORTH --name North --latitude 51.5 --longitude -0.12")
    cli.add_customer()
    cli.add_item(name="Sheet", weight_grams=650)
    ok(
        cli,
        "site add --customer HTL-01 --code near --name Near --window-start 06:00"
        " --window-end 09:00 --latitude 51.51 --longitude -0.12",
    )
    ok(cli, "site add --customer HTL-01 --code far --name Far --latitude 51.53 --longitude -0.12")
    ok(
        cli,
        "contract add --code C-1 --customer HTL-01 --starts 2027-01-01 --site near --plant NORTH",
    )
    ok(cli, "contract line C-1 --item SHT-Q --par 100")
    ok(cli, "contract activate C-1")
    ok(cli, "stock receive --item SHT-Q --quantity 500 --plant NORTH")
    cli.add_vehicle()


def test_territory_and_zone_cli(cli: Cli, capsys) -> None:  # type: ignore[no-untyped-def]
    seed(cli)
    ok(cli, "territory add --code T-1 --name North --plant NORTH")
    ok(cli, "territory assign T-1 --customer HTL-01 --site near")
    ok(cli, "territory show T-1")
    assert "T-1" in capsys.readouterr().out
    ok(cli, "territory sites T-1")
    ok(cli, "territory list")
    # The far site is in no territory: negative reports exit 1.
    assert status(cli, "territory unassigned") == 1
    assert status(cli, "territory coverage --as-of 2027-02-28") == 1
    ok(cli, "territory balance --as-of 2027-02-28")
    ok(cli, "territory assign T-1 --customer HTL-01 --site far")
    assert status(cli, "territory unassigned") == 0
    ok(cli, "territory unassign T-1 --customer HTL-01 --site far")
    ok(cli, "territory pause T-1")
    ok(cli, "territory activate T-1")

    ok(
        cli,
        "zone add --code Z-INNER --name Inner --plant NORTH --min-km-milli 0"
        " --max-km-milli 5000 --fee-cents 450 --min-order-cents 2000",
    )
    ok(cli, "zone list --plant NORTH")
    ok(cli, "zone show Z-INNER")
    ok(cli, "zone classify --customer HTL-01 --site near")
    assert "Z-INNER" in capsys.readouterr().out
    ok(cli, "zone quote --plant NORTH --distance-km-milli 1112 --order-cents 2500")
    assert status(cli, "zone quote --plant NORTH --distance-km-milli 99999") == 1
    ok(cli, "zone classify-all --plant NORTH")
    assert status(cli, "zone no-coordinates") == 0
    ok(cli, "delivery plan --code D-1 --contract C-1 --on 2027-02-01")
    ok(cli, "zone revenue --period-start 2027-02-01 --period-end 2027-02-28")
    ok(cli, "zone pause Z-INNER")
    ok(cli, "zone activate Z-INNER")


def test_vehicle_service_and_fuel_cli(cli: Cli, capsys) -> None:  # type: ignore[no-untyped-def]
    seed(cli)
    ok(
        cli,
        "vehicle-service schedule --vehicle VAN-1 --kind service --interval-days 90"
        " --interval-km 10000 --last-done-on 2026-10-01 --last-odometer-km 50000",
    )
    ok(cli, "vehicle-service schedules --vehicle VAN-1")
    # Due 2026-12-30, so overdue at 2027-01-15: exit 1.
    assert status(cli, "vehicle-service due --as-of 2027-01-15") == 1
    ok(
        cli,
        "vehicle-service record --code M-1 --vehicle VAN-1 --kind service"
        " --performed-on 2027-01-15 --odometer-km 58000 --cost-cents 25000"
        " --downtime-hours 4 --provider Garage",
    )
    ok(cli, "vehicle-service show M-1")
    ok(cli, "vehicle-service list --vehicle VAN-1")
    assert status(cli, "vehicle-service due --as-of 2027-01-15") == 0
    ok(cli, "vehicle-service downtime --period-start 2027-01-01 --period-end 2027-01-31")
    ok(cli, "vehicle-service cost-per-km --period-start 2027-01-01 --period-end 2027-01-31")

    ok(
        cli,
        "fuel record --code F-1 --vehicle VAN-1 --purchased-on 2027-01-01"
        " --litres-milli 50000 --cost-cents 7500 --odometer-km 58000 --full-tank",
    )
    ok(
        cli,
        "fuel record --code F-2 --vehicle VAN-1 --purchased-on 2027-01-15"
        " --litres-milli 40000 --cost-cents 6200 --odometer-km 58500 --full-tank",
    )
    ok(cli, "fuel show F-1")
    ok(cli, "fuel list --vehicle VAN-1")
    ok(cli, "fuel segments --vehicle VAN-1")
    assert "8000" in capsys.readouterr().out
    ok(cli, "fuel summary --vehicle VAN-1")
    assert status(cli, "fuel anomalies --vehicle VAN-1") == 0
    ok(cli, "fuel monthly --period-start 2027-01-01 --period-end 2027-01-31")


def test_driver_hours_and_pod_cli(cli: Cli, capsys) -> None:  # type: ignore[no-untyped-def]
    seed(cli)
    ok(
        cli,
        "route create --code R-1 --name Mon --on 2027-02-01 --vehicle VAN-1"
        " --driver Jo --depot-latitude 51.5 --depot-longitude -0.12",
    )
    ok(
        cli,
        "driver-hours route-shift --code S-1 --route R-1"
        " --starts-at 2027-02-01T05:00 --ends-at 2027-02-01T19:00 --break-minutes 45",
    )
    ok(cli, "driver-hours show S-1")
    ok(cli, "driver-hours list --driver Jo")
    # 14h duty breaches daily driving and duty limits: exit 1.
    assert (
        status(cli, "driver-hours violations --period-start 2027-02-01 --period-end 2027-02-28")
        == 1
    )
    ok(cli, "driver-hours summary --period-start 2027-02-01 --period-end 2027-02-28")
    assert status(cli, "driver-hours rest --driver Jo --as-of 2027-02-02T01:00") == 1
    ok(cli, "driver-hours rest --driver Jo --as-of 2027-02-02T06:00")
    ok(
        cli,
        "driver-hours record --code S-2 --driver Ana --starts-at 2027-02-01T06:00"
        " --ends-at 2027-02-01T12:00 --break-minutes 45",
    )
    ok(cli, "driver-hours void S-2 --reason twice")

    ok(cli, "delivery plan --code D-1 --contract C-1 --on 2027-02-01")
    ok(cli, "delivery line D-1 --item SHT-Q --kind deliver --quantity 10")
    ok(cli, "delivery pick D-1")
    ok(cli, "delivery dispatch D-1")
    ok(cli, "delivery complete D-1")
    # Delivered with no proof yet: coverage exits 1.
    assert status(cli, "pod coverage --period-start 2027-02-01 --period-end 2027-02-28") == 1
    cli.ok(
        "pod",
        "record",
        "--code",
        "POD-1",
        "--delivery",
        "D-1",
        "--received-by",
        "Ana",
        "--received-at",
        "2027-02-01T09:15",
        "--signature",
        "Ana Hotel",
        "--latitude",
        "51.51",
        "--longitude",
        "-0.12",
    )
    ok(cli, "pod show POD-1")
    ok(cli, "pod list --delivery D-1")
    cli.ok("pod", "verify", "POD-1", "--signature", "Ana Hotel")
    assert cli("pod", "verify", "POD-1", "--signature", "Someone Else") == 1
    ok(cli, "pod coverage --period-start 2027-02-01 --period-end 2027-02-28")
    assert status(cli, "pod exceptions --period-start 2027-02-01 --period-end 2027-02-28") == 0


def test_reroute_and_carrier_cli(cli: Cli, capsys) -> None:  # type: ignore[no-untyped-def]
    seed(cli)
    ok(
        cli,
        "contract add --code C-2 --customer HTL-01 --starts 2027-01-01 --site far --plant NORTH",
    )
    ok(cli, "contract line C-2 --item SHT-Q --par 100")
    ok(cli, "contract activate C-2")
    for code, contract in [("D-FAR", "C-2"), ("D-NEAR", "C-1")]:
        ok(cli, f"delivery plan --code {code} --contract {contract} --on 2027-02-01")
        ok(cli, f"delivery line {code} --item SHT-Q --kind deliver --quantity 10")
    ok(
        cli,
        "route create --code R-1 --name Mon --on 2027-02-01 --vehicle VAN-1"
        " --driver Jo --depot-latitude 51.5 --depot-longitude -0.12",
    )
    ok(cli, "route add-stop R-1 --delivery D-FAR")
    ok(cli, "route add-stop R-1 --delivery D-NEAR")
    ok(
        cli,
        "reroute report --code X-1 --route R-1 --kind road_closure"
        " --reported-at 2027-02-01T08:20 --detail bridge-shut",
    )
    ok(cli, "reroute show X-1")
    assert status(cli, "reroute exceptions --route R-1") == 1  # still open
    ok(cli, "reroute plan --route R-1 --exception X-1")
    assert "D-NEAR" in capsys.readouterr().out
    ok(cli, "reroute apply --route R-1 --stops D-NEAR,D-FAR --reason closure")
    ok(cli, "route create --code R-2 --name Over --on 2027-02-01 --vehicle VAN-1 --driver Ana")
    ok(cli, "reroute move-stop --delivery D-FAR --from-route R-1 --to-route R-2")
    ok(cli, "reroute resolve X-1 --resolution diverted --resolved-at 2027-02-01T09:00")
    assert status(cli, "reroute exceptions --route R-1") == 0

    ok(
        cli,
        "zone add --code Z-INNER --name Inner --plant NORTH --min-km-milli 0"
        " --max-km-milli 5000 --fee-cents 450",
    )
    ok(
        cli,
        "carrier add --code FASTCO --name Fast --email ops@fast.example --payment-terms-days 14",
    )
    ok(cli, "carrier show FASTCO")
    ok(cli, "carrier list")
    ok(
        cli,
        "carrier rate --carrier FASTCO --scope-kind zone --scope Z-INNER"
        " --kind per_drop --rate-cents 1200 --effective-from 2027-01-01",
    )
    ok(cli, "carrier rates --carrier FASTCO")
    ok(
        cli,
        "carrier quote --carrier FASTCO --scope-kind zone --scope Z-INNER"
        " --kind per_drop --quantity 3 --on 2027-02-01",
    )
    assert "amount_cents=36.00" in capsys.readouterr().out
    ok(
        cli,
        "carrier assign --code A-1 --carrier FASTCO --assigned-on 2027-02-01"
        " --quoted-cents 3600 --route R-2",
    )
    ok(cli, "carrier assignment A-1")
    ok(cli, "carrier assignments --carrier FASTCO")
    ok(cli, "carrier complete A-1 --actual-cents 3960 --completed-on 2027-02-01")
    # Completed but unpaid: settlement exits 1.
    assert status(cli, "carrier settlement --period-start 2027-02-01 --period-end 2027-02-28") == 1
    ok(cli, "carrier invoice A-1 --reference FC-100")
    ok(cli, "carrier pay A-1 --paid-on 2027-02-15")
    ok(cli, "carrier settlement --period-start 2027-02-01 --period-end 2027-02-28")
    ok(cli, "carrier pause FASTCO")
    ok(cli, "carrier activate FASTCO")
    ok(cli, "carrier retire FASTCO")
