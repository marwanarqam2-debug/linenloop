"""Per-wearer uniform issue and graded return.

An issue snapshots the set composition at contract prices; the
wearer reference is attribution recorded by the operator (a badge
or locker number), not identity proof. The per-wearer allowance
counts sets still out. Returns grade every piece good,
contaminated, damaged or lost: contaminated pieces are accounted
but not back in service -- they wait for a decon batch -- damaged
pieces charge the programme's damage share of replacement, and
lost pieces charge replacement in full.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.defence_common import (
    add_days,
    audit,
    create_row,
    date_text,
    fetch_coded,
    insert_child_row,
    parse_day,
    require_contract_line,
    require_pieces,
    round_div,
    stamp,
)
from linenloop.defence_contracts import fetch_contract
from linenloop.defence_programmes import fetch_programme, get_programme
from linenloop.defence_units import require_active_unit
from linenloop.errors import StateError, ValidationError

_ISSUE_SELECT = (
    "SELECT x.*, u.code AS unit_code, p.code AS programme_code"
    " FROM defence_issues x JOIN defence_units u ON u.id = x.unit_id"
    " JOIN defence_uniform_programmes p ON p.id = x.programme_id"
)
# Return grading per item code: (good, contaminated, damaged, lost).
GradeSpec = dict[str, tuple[int, int, int, int]]


@mutation
def add_issue(
    db: Database,
    actor: str,
    code: str,
    programme_code: str,
    wearer_ref: str,
    issued_on: str,
    sets: int = 1,
) -> Row:
    """Issue sets to one wearer, within the per-wearer allowance.

    The allowance counts sets still out: a wearer holding their full
    entitlement gets nothing more until something comes back, which
    is what stops one locker quietly absorbing a station's stock.
    """
    code = v.require_code(code, "issue code")
    programme = get_programme(db, programme_code)
    if not programme["lines"]:
        raise StateError(f"programme {programme_code} has no set lines; add lines first")
    contract = fetch_contract(db, str(programme["contract_code"]))
    if contract["status"] != "active":
        raise StateError(
            f"contract {programme['contract_code']} is {contract['status']};"
            " issues need an active contract"
        )
    require_active_unit(db, str(programme["unit_code"]))
    sets = v.require_strict_int(sets, "sets", 1, 20)
    wearer = v.require_text(wearer_ref, "wearer reference", 100)
    held = db.query_one(
        "SELECT COALESCE(SUM(sets),0) AS n FROM defence_issues"
        " WHERE programme_id = ? AND wearer_ref = ? AND status = 'issued'",
        (programme["id"], wearer),
    )
    held_sets = int(held["n"]) if held else 0
    if held_sets + sets > int(programme["sets_per_wearer"]):
        raise StateError(
            f"wearer {wearer} already holds {held_sets} set(s); the programme"
            f" allows {programme['sets_per_wearer']} at once"
        )
    issued = parse_day(issued_on, "issued on")
    due = add_days(issued, int(programme["turnaround_days"]))
    pieces = 0
    value = 0
    snapshots: list[tuple[Row, Row, int]] = []
    for line in programme["lines"]:
        priced = require_contract_line(
            db, contract, {"id": line["item_id"], "code": line["item_code"]}
        )
        quantity = int(line["qty_per_set"]) * sets
        pieces += quantity
        value += quantity * int(priced["unit_price_cents"])
        snapshots.append((line, priced, quantity))
    issue_id = create_row(
        db,
        actor,
        "defence_issues",
        "defence_issue",
        "uniform issue",
        {
            "code": code,
            "programme_id": programme["id"],
            "unit_id": programme["unit_id"],
            "wearer_ref": wearer,
            "sets": sets,
            "issued_on": date_text(issued),
            "due_on": date_text(due),
            "status": "issued",
            "pieces": pieces,
            "value_cents": value,
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "programme": programme_code, "wearer": wearer},
    )
    for line, priced, quantity in snapshots:
        insert_child_row(
            db,
            "defence_issue_lines",
            {
                "issue_id": issue_id,
                "item_id": line["item_id"],
                "issued_qty": quantity,
                "unit_price_cents": priced["unit_price_cents"],
                "replacement_cents": priced["replacement_cents"],
            },
        )
    return get_issue(db, code)


def get_issue(db: Database, code: str) -> Row:
    issue = fetch_coded(db, _ISSUE_SELECT, code, "uniform issue")
    issue["lines"] = db.query(
        "SELECT l.*, i.code AS item_code FROM defence_issue_lines l"
        " JOIN items i ON i.id = l.item_id WHERE l.issue_id = ? ORDER BY i.code",
        (issue["id"],),
    )
    issue["outstanding_pieces"] = int(issue["pieces"]) - int(issue["accounted_pieces"])
    return issue


def fetch_issue(db: Database, code: str) -> Row:
    return fetch_coded(db, _ISSUE_SELECT, code, "uniform issue")


@mutation
def return_issue(db: Database, actor: str, code: str, on: str, grading: GradeSpec) -> Row:
    """Grade a return tranche; the issue closes when fully accounted.

    Contaminated pieces count as accounted -- the wearer brought
    them back -- but they are not serviceable, so the contaminated
    total stays on the issue for decon batches to draw against.
    """
    issue = fetch_issue(db, code)
    if issue["status"] != "issued":
        raise StateError(f"issue {code} is {issue['status']}; nothing outstanding")
    returned_on = parse_day(on, "returned on")
    if returned_on < parse_day(str(issue["issued_on"]), "issued on"):
        raise ValidationError("return date is before the issue date")
    if not grading:
        raise ValidationError("a return must grade at least one item")
    rows = db.query(
        "SELECT l.*, i.code AS item_code FROM defence_issue_lines l"
        " JOIN items i ON i.id = l.item_id WHERE l.issue_id = ?",
        (issue["id"],),
    )
    lines = {str(row["item_code"]): row for row in rows}
    for item_code, counts in grading.items():
        good, contaminated, damaged, lost = (
            require_pieces(count, f"{label} quantity for {item_code}")
            for count, label in zip(
                counts, ("good", "contaminated", "damaged", "lost"), strict=True
            )
        )
        line = lines.get(item_code)
        if line is None:
            raise ValidationError(f"issue {code} carries no {item_code}")
        accounted = (
            int(line["returned_good"])
            + int(line["contaminated"])
            + int(line["damaged"])
            + int(line["lost"])
            + good
            + contaminated
            + damaged
            + lost
        )
        if accounted > int(line["issued_qty"]):
            raise ValidationError(
                f"grading {accounted} of {item_code} exceeds the {line['issued_qty']} issued"
            )
        db.execute(
            "UPDATE defence_issue_lines SET returned_good = returned_good + ?,"
            " contaminated = contaminated + ?, damaged = damaged + ?,"
            " lost = lost + ? WHERE id = ?",
            (good, contaminated, damaged, lost, line["id"]),
        )
    programme = fetch_programme(db, str(issue["programme_code"]))
    fresh = db.query("SELECT * FROM defence_issue_lines WHERE issue_id = ?", (issue["id"],))
    accounted_total = sum(
        int(r["returned_good"]) + int(r["contaminated"]) + int(r["damaged"]) + int(r["lost"])
        for r in fresh
    )
    contaminated_total = sum(int(r["contaminated"]) for r in fresh)
    charges = sum(
        round_div(
            int(r["damaged"]) * int(r["replacement_cents"]) * int(programme["damage_bps"]),
            10_000,
        )
        + int(r["lost"]) * int(r["replacement_cents"])
        for r in fresh
    )
    closed = accounted_total == int(issue["pieces"])
    all_lost = closed and sum(int(r["lost"]) for r in fresh) == int(issue["pieces"])
    db.execute(
        "UPDATE defence_issues SET accounted_pieces = ?, contaminated_pieces = ?,"
        " charges_cents = ?, status = ?, returned_on = ? WHERE id = ?",
        (
            accounted_total,
            contaminated_total,
            charges,
            "lost" if all_lost else "returned" if closed else "issued",
            date_text(returned_on) if closed else str(issue["returned_on"]),
            issue["id"],
        ),
    )
    audit(
        db,
        actor,
        "defence_issue.return",
        "defence_issue",
        int(issue["id"]),
        {"code": code, "on": date_text(returned_on), "charges_cents": charges},
    )
    return get_issue(db, code)


def overdue_issues(db: Database, as_of: str, limit: int = 500) -> dict[str, object]:
    """Open issues past their turnaround due date, worst first."""
    day = parse_day(as_of, "as of")
    v.require_int(limit, "limit", 1, 10_000)
    rows = db.query(
        "SELECT x.code, x.wearer_ref, x.due_on, x.pieces, x.accounted_pieces,"
        " u.code AS unit_code, p.code AS programme_code FROM defence_issues x"
        " JOIN defence_units u ON u.id = x.unit_id"
        " JOIN defence_uniform_programmes p ON p.id = x.programme_id"
        " WHERE x.status = 'issued' AND x.due_on < ?"
        " ORDER BY x.due_on, x.code LIMIT ?",
        (date_text(day), limit),
    )
    issues: list[Row] = []
    for row in rows:
        due = parse_day(str(row["due_on"]), "due on")
        issues.append(
            {
                **row,
                "outstanding_pieces": int(row["pieces"]) - int(row["accounted_pieces"]),
                "days_overdue": (day - due).days,
            }
        )
    return {
        "as_of": date_text(day),
        "overdue_issues": len(issues),
        "outstanding_pieces": sum(int(i["outstanding_pieces"]) for i in issues),
        "issues": issues,
        "has_overdue": bool(issues),
    }
