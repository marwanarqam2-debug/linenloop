#!/usr/bin/env python3
"""Verify a release tag matches the package version, in both places.

The version lives in pyproject.toml (packaging) and
``linenloop.__version__`` (runtime). A tag that disagrees with either
would publish an artifact whose name lies about its contents, so the
release workflow runs this before building anything.
"""

from __future__ import annotations

import pathlib
import re
import sys

import tomllib


def package_versions(root: pathlib.Path) -> tuple[str, str]:
    pyproject = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    declared = str(pyproject["project"]["version"])
    init_text = (root / "src" / "linenloop" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'__version__ = "([^"]+)"', init_text)
    if match is None:
        raise SystemExit("could not find __version__ in src/linenloop/__init__.py")
    return declared, match.group(1)


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: check_release_version.py vX.Y.Z", file=sys.stderr)
        return 2
    tag = argv[1]
    if not tag.startswith("v"):
        print(f"release tag must start with 'v': {tag}", file=sys.stderr)
        return 1
    root = pathlib.Path(__file__).resolve().parents[1]
    declared, runtime = package_versions(root)
    if declared != runtime:
        print(f"version mismatch: pyproject {declared} != __version__ {runtime}", file=sys.stderr)
        return 1
    if tag[1:] != declared:
        print(f"tag {tag} does not match package version {declared}", file=sys.stderr)
        return 1
    print(f"release version {declared} matches tag {tag}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
