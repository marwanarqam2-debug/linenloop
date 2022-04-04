"""Documentation guards: examples run, and the reference matches the parser.

Docs that lie are defects. Every ``linenloop`` command shown in the README
and the command reference is executed in order against a fresh database,
and the group/command table in the reference is checked against the real
parser in both directions.
"""

from __future__ import annotations

import argparse
import pathlib
import re
import shlex

import pytest

from linenloop.cli import build_parser, main

ROOT = pathlib.Path(__file__).resolve().parents[1]


def documented_commands(path: pathlib.Path) -> list[list[str]]:
    """Argv lists for every linenloop line inside bash code blocks."""
    commands: list[list[str]] = []
    in_bash = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip() == "```bash":
            in_bash = True
            continue
        if line.strip() == "```":
            in_bash = False
            continue
        if in_bash and line.strip().startswith("linenloop "):
            commands.append(shlex.split(line.strip())[1:])
    return commands


@pytest.mark.parametrize("doc", ["README.md", "docs/commands.md"])
def test_documented_examples_run(doc: str, tmp_path: pathlib.Path) -> None:
    commands = documented_commands(ROOT / doc)
    assert commands, f"no documented commands found in {doc}"
    db = tmp_path / "plant.db"
    for argv in commands:
        argv = [str(db) if arg == "plant.db" else arg for arg in argv]
        status = main(argv)
        if argv[-2:] == ["report", "par-shortages"]:
            # The worked example deliberately ends below par: exit 1 is
            # the documented negative answer, not a failure.
            assert status in (0, 1), f"{doc}: {' '.join(argv)} exited {status}"
        else:
            assert status == 0, f"{doc}: {' '.join(argv)} exited {status}"


def parser_commands() -> dict[str, set[str]]:
    """Group -> leaf commands, from the real parser. Top level under ''."""
    result: dict[str, set[str]] = {"": set()}
    parser = build_parser()
    for action in parser._actions:
        if not isinstance(action, argparse._SubParsersAction):
            continue
        for name, sub in action.choices.items():
            leaves = set()
            for sub_action in sub._actions:
                if isinstance(sub_action, argparse._SubParsersAction):
                    leaves = set(sub_action.choices)
            if leaves:
                result[name] = leaves
            else:
                result[""].add(name)
    return result


def documented_table() -> dict[str, set[str]]:
    text = (ROOT / "docs" / "commands.md").read_text(encoding="utf-8")
    table: dict[str, set[str]] = {}
    for line in text.splitlines():
        match = re.match(r"\| `([^`]+)` \| (.+) \|", line)
        if match:
            group, commands = match.groups()
            table[group] = set(re.findall(r"`([^`]+)`", commands))
        elif line.startswith("| (top level) |"):
            table[""] = set(re.findall(r"`([^`]+)`", line))
    return table


def test_command_reference_matches_parser() -> None:
    documented = documented_table()
    actual = parser_commands()
    assert documented == actual, (
        f"documented-only: { {g: documented[g] - actual.get(g, set()) for g in documented} }; "
        f"parser-only: { {g: actual[g] - documented.get(g, set()) for g in actual} }"
    )


def test_readme_links_exist() -> None:
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    for target in re.findall(r"\]\(([^)]+)\)", text):
        if target.startswith(("http://", "https://", "#")):
            continue
        assert (ROOT / target).exists(), f"README links to missing {target}"
