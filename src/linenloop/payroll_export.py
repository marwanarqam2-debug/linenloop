"""Payroll export rendering and verification, split from payroll_prep.

Exports are deterministic text or CSV whose SHA-256 is stored on the
run, so a re-export can be proved identical to the payment instruction
that was sent.
"""

from __future__ import annotations

import csv
import hashlib
import io

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError
from linenloop.payroll_prep import get_run, list_lines
from linenloop.workforce_common import payroll_line_totals

EXPORT_FORMATS = ("csv", "text")
_COLUMNS = (
    "staff_code",
    "name",
    "role",
    "shifts",
    "paid_minutes",
    "contract_minutes",
    "overtime_minutes",
    "hourly_rate_cents",
    "night_shifts",
    "weekend_shifts",
    "base_cents",
    "premium_cents",
    "allowance_cents",
    "gross_cents",
)


def render_export(run: Row, lines: list[Row], export_format: str) -> str:
    """Deterministic export body: sorted lines, totals, no timestamps.

    Timestamps would make every re-export differ and the stored hash
    useless as proof two files are the same payment instruction.
    """
    v.require_choice(export_format, EXPORT_FORMATS, "export format")
    totals = payroll_line_totals(lines)
    if export_format == "csv":
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(["linenloop-payroll", run["code"], run["period_start"], run["period_end"]])
        writer.writerow(_COLUMNS)
        for line in lines:
            writer.writerow([line[column] for column in _COLUMNS])
        writer.writerow(
            [
                "TOTAL",
                "",
                "",
                sum(int(line["shifts"]) for line in lines),
                totals["paid_minutes"],
                "",
                totals["overtime_minutes"],
                "",
                "",
                "",
                totals["base_cents"],
                totals["premium_cents"],
                totals["allowance_cents"],
                totals["gross_cents"],
            ]
        )
        return buffer.getvalue()
    rows = [
        f"linenloop payroll {run['code']} {run['period_start']} to {run['period_end']}",
        " ".join(_COLUMNS),
    ]
    rows.extend(" ".join(str(line[column]) for column in _COLUMNS) for line in lines)
    rows.append(
        f"TOTAL staff={totals['staff_count']} paid_minutes={totals['paid_minutes']}"
        f" overtime_minutes={totals['overtime_minutes']}"
        f" gross_cents={totals['gross_cents']}"
    )
    return "\n".join(rows) + "\n"


def export_hash(body: str) -> str:
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


@mutation
def export_run(db: Database, actor: str, code: str, export_format: str = "csv") -> Row:
    """Generate the export file body and record its hash.

    Only a finalised run exports; re-exporting an exported run in the
    same format returns the identical body and hash, while a
    different format re-renders and updates the recorded hash.
    """
    export_format = v.require_choice(export_format, EXPORT_FORMATS, "export format")
    run = get_run(db, code)
    if run["status"] not in ("finalised", "exported"):
        raise StateError(f"payroll run {code} is {run['status']}; finalise it before export")
    body = render_export(run, list_lines(db, code), export_format)
    digest = export_hash(body)
    db.execute(
        "UPDATE payroll_runs SET status = 'exported', export_format = ?,"
        " export_hash = ?, exported_at = ? WHERE id = ?",
        (export_format, digest, utc_now(), run["id"]),
    )
    db.audit(
        actor,
        "workforce.payroll_export",
        "payroll_run",
        int(run["id"]),
        {"code": code, "format": export_format, "hash": digest},
    )
    return {**get_run(db, code), "export_body": body}


def verify_export(db: Database, code: str) -> Row:
    """Re-render the recorded format and compare against the hash."""
    run = get_run(db, code)
    if not run["export_hash"]:
        raise StateError(f"payroll run {code} has not been exported")
    body = render_export(run, list_lines(db, code), str(run["export_format"]))
    digest = export_hash(body)
    return {
        "run_code": code,
        "format": run["export_format"],
        "stored_hash": run["export_hash"],
        "computed_hash": digest,
        "matches": 1 if digest == run["export_hash"] else 0,
        "gross_cents": int(run["gross_cents"]),
    }
