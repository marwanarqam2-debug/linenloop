"""Guard: internal working notes and private files never enter the repo."""

import pathlib
import subprocess

FORBIDDEN_NAMES = {"STATE.md", "TODO.md", "PLAN.md", "NOTES.md", "SCRATCH.md", ".env"}
FORBIDDEN_SUFFIXES = (".db", ".log", ".pyc")


def tracked_files() -> list[str]:
    root = pathlib.Path(__file__).resolve().parents[1]
    result = subprocess.run(
        ["git", "-C", str(root), "ls-files"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:  # not a git checkout (e.g. installed sdist)
        return []
    return result.stdout.splitlines()


def test_no_internal_or_private_files_tracked() -> None:
    offenders = [
        path
        for path in tracked_files()
        if pathlib.Path(path).name in FORBIDDEN_NAMES
        or path.endswith(FORBIDDEN_SUFFIXES)
        or "__pycache__" in path
    ]
    assert offenders == []
