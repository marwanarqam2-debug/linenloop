"""Report outputs: CSV formula guard, JSON envelope, HTML/Markdown."""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import pytest

from linenloop import report_outputs as ro
from linenloop.db import Row
from linenloop.errors import ValidationError

RESULT: Row = {
    "dataset": "customers",
    "code": "BY-KIND",
    "name": "By <kind> & co",
    "version": 2,
    "columns": ["kind", "credit", "note"],
    "rows": [
        {"kind": "hotel", "credit": 150000, "note": "=SUM(A1:A9)"},
        {"kind": "hospital", "credit": -500, "note": "a|b\nsecond line"},
        {"kind": "care", "credit": None, "note": "@mention"},
    ],
    "totals": {"credit": 149500},
    "row_count": 3,
    "truncated": True,
    "limit": 3,
    "duration_ms": 4,
}


def test_csv_quoting_and_formula_guard() -> None:
    text = ro.render_csv(RESULT)
    lines = text.splitlines()
    assert lines[0] == "kind,credit,note"
    # Formula-leading text is neutralised; the embedded newline in the
    # second row is quoted by the csv module, so splitlines sees the
    # quoted continuation as its own physical line.
    assert "'=SUM(A1:A9)" in text
    assert "'@mention" in text
    # A genuine negative number stays numeric, unprefixed.
    assert "hospital,-500," in text
    assert "care,,'@mention" in text
    # Totals row labels the first column and fills measure columns.
    assert lines[-1] == "TOTAL,149500,"


@pytest.mark.parametrize("leader", ["=", "+", "-", "@", "\t", "\r"])
def test_csv_formula_leaders_all_guarded(leader: str) -> None:
    result = {**RESULT, "rows": [{"kind": f"{leader}cmd", "credit": 1, "note": ""}], "totals": {}}
    assert f"'{leader}cmd" in ro.render_csv(result)


def test_json_envelope() -> None:
    envelope = json.loads(ro.render_json(RESULT))
    assert envelope["columns"] == ["kind", "credit", "note"]
    assert envelope["rows"][0]["credit"] == 150000
    assert envelope["totals"] == {"credit": 149500}
    metadata = envelope["metadata"]
    assert metadata["dataset"] == "customers"
    assert metadata["code"] == "BY-KIND"
    assert metadata["row_count"] == 3
    assert metadata["truncated"] is True
    assert metadata["generated_at"]


def test_html_escapes_everything() -> None:
    text = ro.render_html(RESULT)
    assert text.startswith("<!DOCTYPE html>")
    assert "By &lt;kind&gt; &amp; co" in text
    assert "<kind>" not in text
    assert "<td>hotel</td><td>150000</td><td>=SUM(A1:A9)</td>" in text
    assert "Result truncated" in text
    assert "<tfoot>" in text
    assert "<td>TOTAL</td><td>149500</td><td></td>" in text
    titled = ro.render_html(RESULT, title="<script>alert(1)</script>")
    assert "<script>" not in titled
    assert "&lt;script&gt;" in titled


def test_markdown_escapes_pipes_and_flattens_newlines() -> None:
    text = ro.render_markdown(RESULT)
    lines = text.splitlines()
    assert lines[0] == "# By <kind> & co"
    assert "| kind | credit | note |" in lines
    assert "| --- | --- | --- |" in lines
    assert "| hospital | -500 | a\\|b second line |" in lines
    assert "| **TOTAL** | **149500** |  |" in lines
    assert lines[-1] == "_Result truncated at the report limit._"


def test_render_dispatch_and_bad_format() -> None:
    assert ro.render(RESULT, "csv") == ro.render_csv(RESULT)
    assert ro.render(RESULT, "markdown").startswith("# ")
    with pytest.raises(ValidationError, match="output format"):
        ro.render(RESULT, "pdf")
    with pytest.raises(ValidationError, match="no column list"):
        ro.render_csv({"rows": []})


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_write_output_permissions_and_hash(tmp_path: Path) -> None:
    target = tmp_path / "nested" / "report.csv"
    written = ro.write_output(RESULT, "csv", target)
    assert written["path"] == str(target)
    assert written["format"] == "csv"
    assert written["bytes"] == target.stat().st_size
    assert len(str(written["sha256"])) == 64
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert target.read_text(encoding="utf-8") == ro.render_csv(RESULT)
    # Overwriting a world-readable file re-tightens it.
    os.chmod(target, 0o644)
    ro.write_output(RESULT, "json", target)
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert json.loads(target.read_text(encoding="utf-8"))["metadata"]["code"] == "BY-KIND"
