"""Render report results to CSV, JSON, HTML and Markdown.

Rendering is pure and defensive, because report cells are other
people's text: CSV cells that a spreadsheet would read as formulas are
prefixed, HTML escapes everything, Markdown escapes pipes and flattens
newlines. Column order always comes from the result's ``columns`` list
(the definition's output order), never from dict iteration over a row
that might be missing a key. Files are written ``0600`` like the
database itself: a report can carry customer pricing.
"""

from __future__ import annotations

import csv
import hashlib
import html
import io
import json
import os
from pathlib import Path
from typing import Any

from linenloop import validation as v
from linenloop.db import Row, utc_now
from linenloop.errors import EnvironmentError_, ValidationError

FORMATS = ("csv", "json", "html", "markdown")
EXTENSIONS = {"csv": "csv", "json": "json", "html": "html", "markdown": "md"}

# Leading characters a spreadsheet treats as the start of a formula.
# A text cell beginning with one is prefixed with a single quote, the
# conventional neutraliser; numeric cells are untouched, so a genuine
# negative amount stays a number.
_FORMULA_LEADERS = ("=", "+", "-", "@", "\t", "\r")


def _columns(result: Row) -> list[str]:
    columns = result.get("columns")
    if not isinstance(columns, list) or not all(isinstance(c, str) for c in columns):
        raise ValidationError("report result has no column list to render")
    return list(columns)


def _rows(result: Row) -> list[Row]:
    rows = result.get("rows")
    if not isinstance(rows, list):
        raise ValidationError("report result has no row list to render")
    return rows


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _csv_cell(value: Any) -> str:
    text = _cell_text(value)
    if isinstance(value, str) and text.startswith(_FORMULA_LEADERS):
        return "'" + text
    return text


def render_csv(result: Row) -> str:
    """CSV with a header row; quoting is the csv module's, always."""
    columns = _columns(result)
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(columns)
    for row in _rows(result):
        writer.writerow([_csv_cell(row.get(column)) for column in columns])
    totals: dict[str, Any] = result.get("totals") or {}
    if totals:
        writer.writerow(
            [
                _csv_cell(totals.get(column, "TOTAL" if index == 0 else ""))
                for index, column in enumerate(columns)
            ]
        )
    return buffer.getvalue()


def render_json(result: Row) -> str:
    """JSON envelope: metadata beside columns, rows and totals."""
    envelope = {
        "metadata": {
            "dataset": result.get("dataset", ""),
            "code": result.get("code", ""),
            "name": result.get("name", ""),
            "version": result.get("version"),
            "row_count": result.get("row_count", len(_rows(result))),
            "truncated": bool(result.get("truncated", False)),
            "limit": result.get("limit"),
            "duration_ms": result.get("duration_ms"),
            "generated_at": utc_now(),
        },
        "columns": _columns(result),
        "rows": _rows(result),
        "totals": result.get("totals") or {},
    }
    return json.dumps(envelope, indent=2, sort_keys=True) + "\n"


def render_html(result: Row, title: str = "") -> str:
    """A minimal standalone HTML document; every cell is escaped."""
    columns = _columns(result)
    heading = title or str(result.get("name") or result.get("dataset") or "Report")
    head = "".join(f"<th>{html.escape(column)}</th>" for column in columns)
    body_rows: list[str] = []
    for row in _rows(result):
        cells = "".join(
            f"<td>{html.escape(_cell_text(row.get(column)))}</td>" for column in columns
        )
        body_rows.append(f"<tr>{cells}</tr>")
    totals: dict[str, Any] = result.get("totals") or {}
    foot = ""
    if totals:
        cells = "".join(
            f"<td>{html.escape(_cell_text(totals.get(column, 'TOTAL' if i == 0 else '')))}</td>"
            for i, column in enumerate(columns)
        )
        foot = f"<tfoot><tr>{cells}</tr></tfoot>"
    truncated = "<p>Result truncated at the report limit.</p>" if result.get("truncated") else ""
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        f"<title>{html.escape(heading)}</title>\n</head>\n<body>\n"
        f"<h1>{html.escape(heading)}</h1>\n{truncated}"
        f"<table>\n<thead><tr>{head}</tr></thead>\n"
        f"<tbody>\n{chr(10).join(body_rows)}\n</tbody>\n{foot}</table>\n"
        "</body>\n</html>\n"
    )


def _markdown_cell(value: Any) -> str:
    # A pipe would split the cell, a newline would split the row; both
    # are flattened rather than dropped so the text stays recognisable.
    return _cell_text(value).replace("|", "\\|").replace("\r\n", " ").replace("\n", " ")


def render_markdown(result: Row, title: str = "") -> str:
    """A GitHub-flavoured Markdown table, totals as a final row."""
    columns = _columns(result)
    lines: list[str] = []
    heading = title or str(result.get("name") or "")
    if heading:
        lines.extend([f"# {heading}", ""])
    lines.append("| " + " | ".join(_markdown_cell(c) for c in columns) + " |")
    lines.append("| " + " | ".join("---" for _ in columns) + " |")
    for row in _rows(result):
        lines.append("| " + " | ".join(_markdown_cell(row.get(c)) for c in columns) + " |")
    totals: dict[str, Any] = result.get("totals") or {}
    if totals:
        cells = [
            _markdown_cell(totals.get(column, "TOTAL" if index == 0 else ""))
            for index, column in enumerate(columns)
        ]
        lines.append("| " + " | ".join("**" + cell + "**" if cell else "" for cell in cells) + " |")
    if result.get("truncated"):
        lines.extend(["", "_Result truncated at the report limit._"])
    return "\n".join(lines) + "\n"


def render(result: Row, format: str, title: str = "") -> str:
    """Render ``result`` in one of :data:`FORMATS`."""
    fmt = v.require_choice(format, FORMATS, "output format")
    if fmt == "csv":
        return render_csv(result)
    if fmt == "json":
        return render_json(result)
    if fmt == "html":
        return render_html(result, title)
    return render_markdown(result, title)


def write_output(result: Row, format: str, path: str | Path, title: str = "") -> Row:
    """Render and write to ``path`` with ``0600`` permissions.

    Overwriting is allowed (a scheduled report may target a stable
    filename) but the file is re-tightened to ``0600`` even if it
    already existed with wider permissions. The SHA-256 of the exact
    bytes is returned, matching the documents module's habit of making
    produced artefacts verifiable after the fact.
    """
    fmt = v.require_choice(format, FORMATS, "output format")
    content = render(result, fmt, title)
    target = Path(path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.fchmod(descriptor, 0o600)
            os.write(descriptor, content.encode("utf-8"))
        finally:
            os.close(descriptor)
    except OSError as exc:
        raise EnvironmentError_(f"cannot write report output {target}: {exc}") from exc
    encoded = content.encode("utf-8")
    return {
        "path": str(target),
        "format": fmt,
        "bytes": len(encoded),
        "sha256": hashlib.sha256(encoded).hexdigest(),
        "row_count": result.get("row_count", len(_rows(result))),
        "truncated": bool(result.get("truncated", False)),
    }
