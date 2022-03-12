#!/usr/bin/env python3
"""Measure duplicated lines, repeated blocks and near-duplicate functions.

Reports exact duplicate-line percentage raw and filtered (blank lines,
comments, imports and pure-punctuation formatting lines removed), repeated
6-line blocks, and function pairs whose token sets are at least 80%
similar. Exits 1 when a ceiling passed on the command line is exceeded,
so CI can ratchet the ceilings down as duplication falls. The filtered
percentage and block count are the gated measures; raw and near-duplicate
pairs are reported so the filter cannot hide real copying.
"""

from __future__ import annotations

import argparse
import ast
import collections
import pathlib
import re
import sys

TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def source_lines(root: pathlib.Path) -> list[tuple[pathlib.Path, int, str]]:
    lines: list[tuple[pathlib.Path, int, str]] = []
    for path in sorted(root.rglob("*.py")):
        for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            lines.append((path, number, raw.strip()))
    return lines


def is_trivial(line: str) -> bool:
    # Pure punctuation (closing brackets, "),", "];") is formatting the
    # formatter chose, not logic anyone copied.
    return (
        not line
        or line.startswith("#")
        or not any(char.isalnum() for char in line)
        or line in {"else:", "try:", "return", '"""'}
        or line.startswith(("import ", "from "))
    )


def duplicate_percent(lines: list[str]) -> tuple[int, float]:
    counts = collections.Counter(lines)
    duplicated = sum(count - 1 for count in counts.values() if count > 1)
    percent = 100.0 * duplicated / len(lines) if lines else 0.0
    return duplicated, percent


def repeated_blocks(lines: list[tuple[pathlib.Path, int, str]]) -> int:
    blocks: collections.Counter[tuple[str, ...]] = collections.Counter()
    by_file: dict[pathlib.Path, list[str]] = collections.defaultdict(list)
    for path, _, line in lines:
        if not is_trivial(line):
            by_file[path].append(line)
    for file_lines in by_file.values():
        for start in range(len(file_lines) - 5):
            blocks[tuple(file_lines[start : start + 6])] += 1
    return sum(1 for count in blocks.values() if count > 1)


def function_tokens(roots: list[pathlib.Path]) -> list[tuple[str, frozenset[str]]]:
    """Token set per function, for near-duplicate detection."""
    functions: list[tuple[str, frozenset[str]]] = []
    for root in roots:
        for path in sorted(root.rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            tree = ast.parse(text)
            source = text.splitlines()
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef) and node.end_lineno is not None:
                    body = "\n".join(source[node.lineno - 1 : node.end_lineno])
                    tokens = frozenset(TOKEN_RE.findall(body))
                    if len(tokens) >= 15:
                        functions.append((f"{path}:{node.name}", tokens))
    return functions


def near_duplicate_pairs(
    functions: list[tuple[str, frozenset[str]]], threshold: float = 0.80
) -> list[tuple[float, str, str]]:
    pairs: list[tuple[float, str, str]] = []
    for index, (name_a, tokens_a) in enumerate(functions):
        for name_b, tokens_b in functions[index + 1 :]:
            union = tokens_a | tokens_b
            similarity = len(tokens_a & tokens_b) / len(union) if union else 0.0
            if similarity >= threshold:
                pairs.append((similarity, name_a, name_b))
    return sorted(pairs, reverse=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("roots", nargs="+", type=pathlib.Path)
    parser.add_argument("--max-duplicate-percent", type=float, default=100.0)
    parser.add_argument("--max-repeated-blocks", type=int, default=10**9)
    parser.add_argument("--show-pairs", type=int, default=5)
    args = parser.parse_args(argv)

    lines: list[tuple[pathlib.Path, int, str]] = []
    for root in args.roots:
        lines.extend(source_lines(root))
    raw = [line for _, _, line in lines if line]
    meaningful = [line for _, _, line in lines if not is_trivial(line)]
    raw_duplicated, raw_percent = duplicate_percent(raw)
    duplicated, percent = duplicate_percent(meaningful)
    repeated = repeated_blocks(lines)
    pairs = near_duplicate_pairs(function_tokens(args.roots))

    print(f"lines: {len(raw)} raw, {len(meaningful)} meaningful")
    print(f"duplicate lines raw: {raw_duplicated} ({raw_percent:.2f}%)")
    print(f"duplicate lines filtered: {duplicated} ({percent:.2f}%)")
    print(f"repeated 6-line blocks: {repeated}")
    print(f"near-duplicate function pairs (>=0.80): {len(pairs)}")
    for similarity, name_a, name_b in pairs[: args.show_pairs]:
        print(f"  {similarity:.2f} {name_a} ~ {name_b}")
    if percent > args.max_duplicate_percent:
        print(f"FAIL: duplicate percent {percent:.2f} over {args.max_duplicate_percent}")
        return 1
    if repeated > args.max_repeated_blocks:
        print(f"FAIL: repeated blocks {repeated} over {args.max_repeated_blocks}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
