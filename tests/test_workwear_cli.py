"""Workwear CLI leaves: exit codes 0/1/2 through the real entry point.

Commands are written as argv strings and split, so each leaf call
reads as the command an operator would type.
"""

from __future__ import annotations

import json

from conftest import Cli
from workwear_seed import MODEL_PARAMS


def ok(cli: Cli, line: str, actor: str | None = "sam") -> None:
    cli.ok(*line.split(), actor=actor)


def exits(cli: Cli, line: str, expected: int, actor: str | None = "sam") -> None:
    assert cli(*line.split(), actor=actor) == expected, line


def _seed_cli(cli: Cli) -> None:
    ok(cli, "customer add --code IND-01 --name Forge --kind other")
    ok(cli, "site add --customer IND-01 --code plant-a --name PlantA")
    ok(
        cli,
        "item add --code JKT-01 --name Jacket --category uniform --rental 3.00 --replacement 60.00",
    )
    ok(
        cli,
        "wearer add --code W-1 --customer IND-01 --name Ada --site plant-a --department production",
    )


def _category_and_requirement(cli: Cli) -> None:
    ok(
        cli,
        "workwear ppe-category-add --code RESP --name Respirator"
        " --body-area respiratory --inspection-interval-days 90"
        " --max-service-days 1095 --requires-fit-test",
    )
    ok(
        cli,
        "workwear ppe-requirement-add --code REQ-1 --customer IND-01"
        " --category RESP --min-quantity 1 --effective-from 2027-01-01"
        " --site plant-a",
    )


def test_ppe_cli_flow_and_exit_codes(cli: Cli) -> None:
    _seed_cli(cli)
    _category_and_requirement(cli)
    # Non-compliant wearer: exit 1, not an error.
    exits(cli, "workwear ppe-compliance --wearer W-1 --as-of 2027-02-01", 1)
    exits(cli, "workwear ppe-site-compliance --customer IND-01 --as-of 2027-02-01", 1)
    ok(cli, "workwear ppe-asset-add --code RESP-001 --category RESP --manufactured-on 2027-01-01")
    ok(cli, "workwear ppe-issue --code ISS-1 --asset RESP-001 --wearer W-1 --issued-on 2027-01-10")
    # Still no fit test: exit 1.
    exits(cli, "workwear ppe-compliance --wearer W-1 --as-of 2027-02-01", 1)
    ok(
        cli,
        "workwear ppe-fit-test --code FIT-1 --wearer W-1 --category RESP"
        " --tested-on 2027-01-05 --expires-on 2028-01-05 --result pass"
        " --method quantitative",
    )
    ok(cli, "workwear ppe-compliance --wearer W-1 --as-of 2027-02-01")
    ok(cli, "workwear ppe-site-compliance --customer IND-01 --as-of 2027-02-01")
    # Inspection due report: exit 1 when rows, 0 when none.
    ok(cli, "workwear ppe-inspection-due --as-of 2027-02-01 --within-days 0")
    exits(cli, "workwear ppe-inspection-due --as-of 2027-04-02 --within-days 0", 1)
    ok(
        cli,
        "workwear ppe-inspect --code INSP-1 --asset RESP-001"
        " --inspected-on 2027-04-02 --result pass",
    )
    ok(cli, "workwear ppe-return ISS-1 --returned-on 2027-04-03 --condition serviceable")
    # Bad input: exit 2.
    exits(cli, "workwear ppe-asset-add --code X --category NOPE --manufactured-on 2027-01-01", 2)
    exits(cli, "workwear ppe-compliance --wearer W-1 --as-of soon", 2)
    ok(cli, "workwear ppe-category-list")
    ok(cli, "workwear ppe-requirement-list --customer IND-01")
    ok(cli, "workwear ppe-asset-list --category RESP")


def test_escalation_cli(cli: Cli) -> None:
    _seed_cli(cli)
    _category_and_requirement(cli)
    exits(cli, "workwear ppe-escalate --customer IND-01 --as-of 2027-02-01 --grace-days 7", 1)
    exits(cli, "workwear ppe-escalations --status open", 1)
    ok(cli, "workwear ppe-escalation-decide ESC-0001 --status acknowledged")
    ok(
        cli,
        "workwear ppe-escalation-decide ESC-0001 --status resolved"
        " --resolution issued --resolved-on 2027-02-05",
    )
    ok(
        cli,
        "workwear ppe-escalation-decide ESC-0002 --status waived"
        " --resolution booked --resolved-on 2027-02-05",
    )
    ok(cli, "workwear ppe-escalations --status open")
    ok(cli, "workwear ppe-requirement-retire REQ-1")
    ok(cli, "workwear ppe-category-retire RESP")


def test_personalisation_cli(cli: Cli) -> None:
    _seed_cli(cli)
    spec = (
        "workwear spec-add --code LOGO-1 --customer IND-01 --name Logo"
        " --method embroidery --placement left_chest --width-mm 80"
        " --height-mm 40 --colours NAVY,WHITE --max-chars 20"
        " --setup 25.00 --unit 4.50"
    )
    ok(cli, spec)
    # Fractional cents refused.
    exits(cli, spec.replace("LOGO-1", "LOGO-2").replace("25.00", "25.005"), 2)
    # Creator cannot approve; second actor can.
    exits(cli, "workwear spec-approve LOGO-1", 2)
    ok(cli, "workwear spec-approve LOGO-1", actor="pat")
    ok(cli, "workwear spec-list --customer IND-01")
    ok(cli, "workwear order-create --code ORD-1 --spec LOGO-1 --item JKT-01 --due-on 2027-02-01")
    ok(cli, "workwear order-line ORD-1 --text Ada --wearer W-1")
    ok(cli, "workwear order-submit ORD-1")
    exits(cli, "workwear order-approve ORD-1", 2)
    ok(cli, "workwear order-approve ORD-1", actor="pat")
    ok(cli, "workwear order-produce ORD-1")
    ok(cli, "workwear order-complete ORD-1 --completed-on 2027-01-25")
    ok(cli, "workwear order-show ORD-1")
    ok(cli, "workwear order-list --status completed")
    ok(cli, "workwear order-create --code ORD-2 --spec LOGO-1 --item JKT-01 --due-on 2027-02-01")
    ok(cli, "workwear order-cancel ORD-2 --reason changed")
    ok(cli, "workwear order-create --code ORD-3 --spec LOGO-1 --item JKT-01 --due-on 2027-02-01")
    ok(cli, "workwear order-line ORD-3 --text Ada")
    ok(cli, "workwear order-submit ORD-3")
    ok(cli, "workwear order-reject ORD-3 --reason colours", actor="pat")


def test_locker_cli(cli: Cli) -> None:
    _seed_cli(cli)
    for bank, prefix, kind in (("BANK-C", "CLN", "clean"), ("BANK-S", "SOL", "soiled")):
        ok(cli, f"workwear bank-add --code {bank} --customer IND-01 --site plant-a --name {bank}")
        ok(
            cli,
            f"workwear locker-generate --bank {bank} --prefix {prefix}"
            f" --first-number 1 --count 4 --compartment-kind {kind}"
            " --capacity-pieces 10",
        )
    ok(cli, "workwear locker-list --bank BANK-C")
    ok(
        cli,
        "workwear locker-assign --code ASG-1 --locker CLN-01 --wearer W-1 --assigned-on 2027-01-10",
    )
    ok(
        cli,
        "workwear locker-assign --code ASG-2 --locker SOL-01 --wearer W-1 --assigned-on 2027-01-10",
    )
    ok(
        cli,
        "workwear round-create --code RND-1 --customer IND-01 --site plant-a"
        " --scheduled-on 2027-01-13",
    )
    ok(cli, "workwear round-line RND-1 --locker SOL-01 --kind collect_soiled --planned-pieces 5")
    ok(cli, "workwear round-line RND-1 --locker CLN-01 --kind deliver_clean --planned-pieces 5")
    exits(cli, "workwear round-complete RND-1 --completed-on 2027-01-13", 2)
    ok(
        cli,
        "workwear round-line-complete RND-1 --locker SOL-01"
        " --kind collect_soiled --actual-pieces 4",
    )
    ok(
        cli,
        "workwear round-line-complete RND-1 --locker CLN-01 --kind deliver_clean --actual-pieces 5",
    )
    ok(cli, "workwear round-complete RND-1 --completed-on 2027-01-13")
    ok(cli, "workwear locker-occupancy --bank BANK-C")
    ok(cli, "workwear locker-occupancy --customer IND-01 --site plant-a")
    exits(cli, "workwear locker-occupancy", 2)
    ok(cli, "workwear locker-release ASG-1 --released-on 2027-02-01")


def test_cost_cli(cli: Cli) -> None:
    _seed_cli(cli)
    cli.ok(
        "workwear",
        "model-create",
        "--code",
        "MODEL-1",
        "--name",
        "Forge",
        "--params",
        json.dumps(MODEL_PARAMS),
        "--customer",
        "IND-01",
    )
    ok(cli, "workwear evaluate MODEL-1")
    ok(cli, "workwear break-even MODEL-1")
    ok(cli, "workwear sensitivity MODEL-1 --field rental_cents_per_set_week --deltas=-1000,0,1000")
    exits(cli, "workwear sensitivity MODEL-1 --field wearers --deltas soon", 2)
    # Scenario against a draft model is refused.
    assert (
        cli(
            "workwear",
            "scenario-create",
            "--code",
            "SCN-1",
            "--model",
            "MODEL-1",
            "--label",
            "Double",
            "--overrides",
            '{"wearers": 100}',
        )
        == 2
    )
    ok(cli, "workwear model-activate MODEL-1")
    cli.ok(
        "workwear",
        "scenario-create",
        "--code",
        "SCN-1",
        "--model",
        "MODEL-1",
        "--label",
        "Double",
        "--overrides",
        '{"wearers": 100}',
    )
    # Float parameter in JSON refused.
    bad = json.dumps(dict(MODEL_PARAMS, wearers=50.5))
    assert (
        cli("workwear", "model-create", "--code", "MODEL-2", "--name", "Bad", "--params", bad) == 2
    )
    exits(cli, "workwear evaluate NOPE", 2)


def test_workwear_requires_actor(cli: Cli) -> None:
    _seed_cli(cli)
    exits(
        cli,
        "workwear ppe-category-add --code RESP --name R"
        " --body-area respiratory --inspection-interval-days 90",
        2,
        actor=None,
    )
