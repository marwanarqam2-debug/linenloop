"""The lazy command-group registry cannot drift from the full parser."""

from __future__ import annotations

import argparse

import pytest
from tests.conftest import Cli

from linenloop.cli import _peek_group, build_parser, main
from linenloop.cli.registry import GROUPS


def _group_action(parser: argparse.ArgumentParser) -> argparse.Action:
    return next(action for action in parser._actions if action.dest == "group")


def test_registry_matches_full_parser_groups_and_help() -> None:
    action = _group_action(build_parser())
    assert list(action.choices or {}) == list(GROUPS)
    helps = {choice.dest: choice.help for choice in action._choices_actions}  # type: ignore[attr-defined]
    assert helps == {name: entry[2] for name, entry in GROUPS.items()}


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["events", "venue-list"], "events"),
        (["--db", "x.db", "--actor", "sam", "events", "venue-list"], "events"),
        (["--db=x.db", "--json", "maritime", "port-list"], "maritime"),
        (["--log-level", "DEBUG", "customer", "list"], "customer"),
        (["--help"], ""),
        (["--version"], ""),
        (["no-such-group", "list"], ""),
        (["--bogus", "events"], ""),
        ([], ""),
    ],
)
def test_peek_group(argv: list[str], expected: str) -> None:
    assert _peek_group(argv) == expected


def test_lazy_group_command_runs_end_to_end(cli: Cli) -> None:
    cli.ok(
        "events",
        "venue-add",
        "--code",
        "FEST",
        "--name",
        "Festival",
        "--kind",
        "festival_site",
        "--capacity",
        "500",
    )
    assert cli("events", "venue-list") == 0
    assert cli("maritime", "port-list") == 0


def test_unknown_group_still_lists_every_group(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["no-such-group"])
    assert excinfo.value.code == 2
    assert "events" in capsys.readouterr().err
