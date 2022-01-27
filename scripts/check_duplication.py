#!/usr/bin/env python3
"""Measure duplicated lines and repeated blocks in the Python sources.

Reports exact duplicate-line percentage (raw, and filtered to lines that
are not blank, comments, or trivial punctuation) plus repeated 6-line
blocks. Exits 1 when a ceiling passed on the command line is exceeded, so
CI can ratchet the ceilings down as duplication falls.
"""

from __future__ import annotations

import argparse
import collections
import pathlib
import sys


def source_lines(root: pathlib.Path) -> list[tuple[pathlib.Path, int, str]]:
    lines: list[tuple[pathlib.Path, int, str]] = []
    for path in sorted(root.rglob("*.py")):
        for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            lines.append((path, number, raw.strip()))
    return lines


def is_trivial(line: str) -> bool:
    return (
        not line
        or line.startswith("#")
        or line in {"(", ")", "[", "]", "{", "}", "else:", "try:", "return", '"""'}
        or line.startswith(("import ", "from "))
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("roots", nargs="+", type=pathlib.Path)
    parser.add_argument("--max-duplicate-percent", type=float, default=100.0)
    parser.add_argument("--max-repeated-blocks", type=int, default=10**9)
    args = parser.parse_args(argv)

    lines: list[tuple[pathlib.Path, int, str]] = []
    for root in args.roots:
        lines.extend(source_lines(root))
    meaningful = [line for _, _, line in lines if not is_trivial(line)]
    counts = collections.Counter(meaningful)
    duplicated = sum(count - 1 for count in counts.values() if count > 1)
    percent = 100.0 * duplicated / len(meaningful) if meaningful else 0.0

    blocks: collections.Counter[tuple[str, ...]] = collections.Counter()
    by_file: dict[pathlib.Path, list[str]] = collections.defaultdict(list)
    for path, _, line in lines:
        if not is_trivial(line):
            by_file[path].append(line)
    for file_lines in by_file.values():
        for start in range(len(file_lines) - 5):
            blocks[tuple(file_lines[start : start + 6])] += 1
    repeated = sum(1 for count in blocks.values() if count > 1)

    print(f"meaningful lines: {len(meaningful)}")
    print(f"duplicate lines: {duplicated} ({percent:.2f}%)")
    print(f"repeated 6-line blocks: {repeated}")
    if percent > args.max_duplicate_percent:
        print(f"FAIL: duplicate percent {percent:.2f} over {args.max_duplicate_percent}")
        return 1
    if repeated > args.max_repeated_blocks:
        print(f"FAIL: repeated blocks {repeated} over {args.max_repeated_blocks}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
