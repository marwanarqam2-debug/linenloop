"""The release gate: second-person release and rejection of batches.

Split from :mod:`linenloop.pharma_batches` at the decision seam:
planning, processing and dose evidence there; the gated decision
here. Every gate is re-evaluated at decision time -- dose count and
window, required bioburden/endotoxin results passing with no failing
result on record, no open out-of-spec investigation, no open major
or critical deviation, programme still active -- and blockers are
named, never silent. The releaser may be neither the processor nor
the submitter; rejection likewise needs a second person and a reason.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, ValidationError
from linenloop.pharma_batches import TRANSITIONS, get_batch
from linenloop.pharma_common import audit_row, move_row_status, require_second_person


def release_gates(db: Database, batch: Row) -> dict[str, object]:
    """Every release gate, evaluated now; blockers named, never silent."""
    blockers: list[str] = []
    if str(batch["status"]) != "quarantine":
        blockers.append(f"batch is {batch['status']}, not quarantine")
    if int(batch["dosimeter_count"]) < int(batch["required_dosimeters"]):
        blockers.append(
            f"{batch['dosimeter_count']} of {batch['required_dosimeters']}"
            " dosimeter readings recorded"
        )
    elif not batch["dose_within_window"]:
        blockers.append("dose readings sit outside the target window")
    required_kinds = (
        ("bioburden", "endotoxin") if int(batch["sterile_required"]) else ("bioburden",)
    )
    tests = db.query(
        "SELECT test_kind, outcome, COUNT(*) AS n FROM pharma_test_results"
        " WHERE batch_id = ? AND status = 'recorded' GROUP BY test_kind, outcome",
        (batch["id"],),
    )
    passed = {str(t["test_kind"]) for t in tests if t["outcome"] == "pass"}
    failed = {str(t["test_kind"]) for t in tests if t["outcome"] == "fail"}
    for kind in required_kinds:
        if kind not in passed:
            blockers.append(f"no passing {kind} result recorded")
    if failed:
        blockers.append(f"failing result(s) on record: {', '.join(sorted(failed))}")
    open_oos = db.query_one(
        "SELECT COUNT(*) AS n FROM pharma_oos_investigations"
        " WHERE batch_id = ? AND status IN ('open', 'investigating')",
        (batch["id"],),
    )
    if open_oos and int(open_oos["n"]):
        blockers.append(f"{open_oos['n']} open out-of-spec investigation(s)")
    open_dev = db.query_one(
        "SELECT COUNT(*) AS n FROM pharma_deviations WHERE batch_id = ?"
        " AND status IN ('open', 'investigating')"
        " AND severity IN ('major', 'critical')",
        (batch["id"],),
    )
    if open_dev and int(open_dev["n"]):
        blockers.append(f"{open_dev['n']} open major/critical deviation(s)")
    if str(batch["programme_status"]) != "active":
        blockers.append(f"programme is {batch['programme_status']}, not active")
    return {
        "batch_code": batch["code"],
        "ready": not blockers,
        "blockers": blockers,
        "required_test_kinds": list(required_kinds),
    }


@mutation
def release_batch(db: Database, actor: str, code: str, released_on: str) -> Row:
    """Second-person release; every gate re-checked at decision time."""
    batch = get_batch(db, code)
    day = v.parse_date(released_on, "released on")
    if batch["submitted_on"] and day.isoformat() < str(batch["submitted_on"]):
        raise ValidationError("released on is before submitted on")
    require_second_person(actor, str(batch["processed_by"]), "batch release")
    require_second_person(actor, str(batch["submitted_by"]), "batch release")
    gates = release_gates(db, batch)
    if not gates["ready"]:
        blockers = gates["blockers"]
        named = blockers if isinstance(blockers, list) else []
        raise ConflictError(f"batch {code} is not releasable: " + "; ".join(str(b) for b in named))
    processed = v.parse_date(str(batch["processed_on"]), "processed on")
    expiry = v.date_text(v.add_days(processed, int(batch["shelf_life_days"])))
    move_row_status(
        db,
        actor,
        "pharma_sterilisation_batches",
        "pharma_batch",
        "batch",
        batch,
        "released",
        TRANSITIONS,
        extra={
            "released_on": day.isoformat(),
            "released_by": actor,
            "sterile_expiry_on": expiry,
        },
        detail={
            "code": code,
            "from": "quarantine",
            "to": "released",
            "sterile_expiry_on": expiry,
            "total_cents": batch["total_cents"],
        },
    )
    return get_batch(db, code)


@mutation
def reject_batch(db: Database, actor: str, code: str, rejected_on: str, reason: str) -> Row:
    batch = get_batch(db, code)
    day = v.parse_date(rejected_on, "rejected on")
    reason = v.require_text(reason, "reject reason", 500)
    require_second_person(actor, str(batch["processed_by"]), "batch rejection")
    move_row_status(
        db,
        actor,
        "pharma_sterilisation_batches",
        "pharma_batch",
        "batch",
        batch,
        "rejected",
        TRANSITIONS,
        extra={"reject_reason": reason},
        detail={
            "code": code,
            "from": batch["status"],
            "to": "rejected",
            "rejected_on": day.isoformat(),
            "reason": reason,
        },
    )
    audit_row(
        db,
        actor,
        "pharma_batch.reject",
        "pharma_batch",
        int(batch["id"]),
        {"code": code, "rejected_on": day.isoformat(), "reason": reason},
    )
    return get_batch(db, code)
