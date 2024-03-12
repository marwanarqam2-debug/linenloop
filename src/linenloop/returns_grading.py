"""Returns grading and disposition routing.

Each line grades once in full (A wash, B repair, C downgrade,
D disposal; counts sum to receipt). Routing prices handling at
centre rates and moves stock pools when the operator states
where stock sits; contaminated disposal completes first.
"""

from __future__ import annotations

from linenloop import inventory, returns_centres, returns_intakes
from linenloop import supply_common as sc
from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, NotFoundError, StateError

GRADES = ("a", "b", "c", "d")
GRADE_DISPOSITION = {"a": "wash", "b": "repair", "c": "downgrade", "d": "disposal"}
# Recovery value as a share of replacement cost, in basis points.
GRADE_RECOVERY_BPS = {"a": 9000, "b": 6000, "c": 2500, "d": 0}
STOCK_FROM = ("customer", "transit", "none")
_STOCK_TARGET = {
    "wash": "wash",
    "repair": "repair",
    "downgrade": "plant",
    "disposal": "retired",
}


def _line(db: Database, intake_id: int, item_code: str) -> Row:
    item = sc.item_ref(db, item_code, active=False)
    row = db.query_one(
        "SELECT l.*, i.code AS item_code FROM returns_lines l"
        " JOIN items i ON i.id = l.item_id WHERE l.intake_id = ? AND l.item_id = ?",
        (intake_id, item["id"]),
    )
    if row is None:
        raise ConflictError(f"intake has no line for item {item_code}")
    return row


@mutation
def grade_line(
    db: Database,
    actor: str,
    intake_code: str,
    item_code: str,
    grades: dict[str, int],
    at: str,
    reason: str = "",
    contaminated: bool = False,
) -> Row:
    intake = returns_intakes.get_intake(db, intake_code)
    if intake["status"] not in ("counted", "grading"):
        raise StateError(
            f"intake {intake_code} is {intake['status']}; grading needs a counted intake"
        )
    if int(intake["line_pieces"]) != int(intake["counted_pieces"] or 0):
        raise ConflictError(
            f"intake {intake_code} lines total {intake['line_pieces']} pieces but"
            f" {intake['counted_pieces']} were counted; reconcile before grading"
        )
    if set(grades) != set(GRADES):
        raise ConflictError(
            f"grades must state exactly a, b, c and d; got {', '.join(sorted(grades))}"
        )
    counts = {
        grade: sc.require_quantity(grades[grade], f"grade {grade}", 0, 1_000_000)
        for grade in GRADES
    }
    line = _line(db, int(intake["id"]), item_code)
    if int(line["graded"]):
        raise ConflictError(f"line {item_code} on intake {intake_code} is already graded")
    if sum(counts.values()) != int(line["quantity_received"]):
        raise ConflictError(
            f"grades sum to {sum(counts.values())}; line {item_code} received"
            f" {line['quantity_received']}"
        )
    if counts["d"] > 0 and not reason.strip():
        raise ConflictError("grade d (disposal) needs a reason")
    if contaminated and counts["d"] == 0:
        raise ConflictError("contaminated pieces grade d; none were declared")
    moment = sc.parse_moment(at, "at")
    counted_at = sc.parse_moment(str(intake["counted_at"]), "counted at")
    if moment < counted_at:
        raise ConflictError("grading cannot precede counting")
    for grade in GRADES:
        db.execute(
            "INSERT INTO returns_grade_counts (line_id, grade, disposition, quantity,"
            " reason, graded_at, actor) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                line["id"],
                grade,
                GRADE_DISPOSITION[grade],
                counts[grade],
                v.optional_text(reason, "reason") if grade == "d" else "",
                sc.format_moment(moment),
                actor,
            ),
        )
    db.execute("UPDATE returns_lines SET graded = 1 WHERE id = ?", (line["id"],))
    if contaminated:
        db.execute(
            "UPDATE returns_intakes SET contaminated_pieces = contaminated_pieces + ? WHERE id = ?",
            (counts["d"], intake["id"]),
        )
    remaining = db.query_one(
        "SELECT COUNT(*) AS n FROM returns_lines WHERE intake_id = ? AND graded = 0",
        (intake["id"],),
    )
    status = "graded" if remaining is not None and int(remaining["n"]) == 0 else "grading"
    db.execute("UPDATE returns_intakes SET status = ? WHERE id = ?", (status, intake["id"]))
    db.audit(
        actor,
        "returns_intake.grade",
        "returns_intake",
        int(intake["id"]),
        {
            "code": intake_code,
            "item": item_code,
            **counts,
            "contaminated": contaminated,
        },
    )
    return returns_intakes.get_intake(db, intake_code)


def list_dispositions(db: Database, intake_code: str) -> list[Row]:
    intake = returns_intakes.get_intake(db, intake_code)
    return db.query(
        "SELECT d.*, i.code AS item_code FROM returns_dispositions d"
        " JOIN items i ON i.id = d.item_id WHERE d.intake_id = ? ORDER BY d.code",
        (intake["id"],),
    )


@mutation
def route_dispositions(
    db: Database, actor: str, intake_code: str, stock_from: str, at: str
) -> list[Row]:
    intake = returns_intakes.get_intake(db, intake_code)
    if intake["status"] != "graded":
        raise StateError(f"intake {intake_code} is {intake['status']}; routing needs graded")
    stock_from = v.require_choice(stock_from, STOCK_FROM, "stock from")
    if stock_from == "customer" and intake["customer_id"] is None:
        raise ConflictError(f"intake {intake_code} has no customer to take stock from")
    moment = sc.parse_moment(at, "at")
    centre = returns_centres.get_centre(db, str(intake["centre_code"]))
    graded = db.query(
        "SELECT g.*, l.item_id, i.code AS item_code FROM returns_grade_counts g"
        " JOIN returns_lines l ON l.id = g.line_id"
        " JOIN items i ON i.id = l.item_id"
        " WHERE l.intake_id = ? AND g.quantity > 0 ORDER BY i.code, g.grade",
        (intake["id"],),
    )
    # Check the whole stock move before writing any of it: a route
    # that half-moves pools and then fails is worse than a refusal.
    if stock_from != "none":
        needed: dict[str, int] = {}
        for row in graded:
            key = str(row["item_code"])
            needed[key] = needed.get(key, 0) + int(row["quantity"])
        for item_code, quantity in needed.items():
            have = inventory.pool_balance(
                db,
                item_code,
                stock_from,
                customer_code=str(intake["customer_code"]) if stock_from == "customer" else None,
                plant_code=str(centre["plant_code"]) if stock_from == "transit" else None,
            )
            if have < quantity:
                raise ConflictError(
                    f"insufficient {item_code} stock in {stock_from}: have {have}, need {quantity}"
                )
    contaminated_left = int(intake["contaminated_pieces"])
    for row in graded:
        disposition = str(row["disposition"])
        rate = int(centre[returns_centres.RATE_COLUMNS[disposition]])
        quantity = int(row["quantity"])
        is_contaminated = 0
        if disposition == "disposal" and contaminated_left > 0:
            is_contaminated = 1
            contaminated_left -= quantity
        code = f"{intake_code}-{row['item_code']}-{row['grade']}"
        db.execute(
            "INSERT INTO returns_dispositions (code, intake_id, line_id, item_id,"
            " grade, disposition, quantity, stock_from, handling_cents,"
            " contaminated, routed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                intake["id"],
                row["line_id"],
                row["item_id"],
                row["grade"],
                disposition,
                quantity,
                stock_from,
                quantity * rate,
                is_contaminated,
                sc.format_moment(moment),
            ),
        )
        if stock_from != "none":
            target = _STOCK_TARGET[disposition]
            customer_id = int(intake["customer_id"]) if stock_from == "customer" else None
            from_plant = int(centre["plant_id"]) if stock_from == "transit" else 0
            inventory.apply_pool_delta(
                db, int(row["item_id"]), stock_from, -quantity, customer_id, from_plant
            )
            inventory.apply_pool_delta(
                db, int(row["item_id"]), target, quantity, None, int(centre["plant_id"])
            )
            inventory.record_movement(
                db,
                actor,
                int(row["item_id"]),
                stock_from,
                target,
                quantity,
                f"returns {intake_code} grade {row['grade']}",
                customer_id=customer_id,
                from_plant_id=from_plant,
                to_plant_id=int(centre["plant_id"]),
            )
    db.execute(
        "UPDATE returns_intakes SET status = 'dispositioned' WHERE id = ?",
        (intake["id"],),
    )
    db.audit(
        actor,
        "returns_intake.route",
        "returns_intake",
        int(intake["id"]),
        {"code": intake_code, "stock_from": stock_from, "dispositions": len(graded)},
    )
    return list_dispositions(db, intake_code)


@mutation
def complete_disposition(db: Database, actor: str, code: str, destination_ref: str, at: str) -> Row:
    row = db.query_one(
        "SELECT d.*, i.code AS intake_code FROM returns_dispositions d"
        " JOIN returns_intakes i ON i.id = d.intake_id WHERE d.code = ?",
        (v.require_code(code, "disposition code"),),
    )
    if row is None:
        raise NotFoundError(f"no such returns disposition: {code}")
    if row["status"] != "routed":
        raise StateError(f"disposition {code} is {row['status']}")
    destination_ref = v.require_text(destination_ref, "destination reference")
    moment = sc.parse_moment(at, "at")
    routed = sc.parse_moment(str(row["routed_at"]), "routed at")
    if moment < routed:
        raise ConflictError("completion cannot precede routing")
    if not int(row["contaminated"]):
        pending = db.query_one(
            "SELECT COUNT(*) AS n FROM returns_dispositions WHERE intake_id = ?"
            " AND contaminated = 1 AND status = 'routed'",
            (row["intake_id"],),
        )
        if pending is not None and int(pending["n"]) > 0:
            raise ConflictError(
                "contaminated disposal on this intake completes before other dispositions travel"
            )
    db.execute(
        "UPDATE returns_dispositions SET status = 'completed', destination_ref = ?,"
        " completed_at = ? WHERE id = ?",
        (destination_ref, sc.format_moment(moment), row["id"]),
    )
    db.audit(
        actor,
        "returns_disposition.complete",
        "returns_disposition",
        int(row["id"]),
        {"code": code, "destination_ref": destination_ref},
    )
    updated = db.query_one("SELECT * FROM returns_dispositions WHERE id = ?", (row["id"],))
    return updated if updated is not None else row
