"""Decontamination batches for contaminated uniform pieces.

A batch draws against one issue's contaminated pieces -- never more
than came back contaminated and not already batched -- and runs at
the programme's protocol or stricter, because a smoke protocol on
chemical contamination is how kit gets cleared that should not be.
Completion splits the batch into cleared, failed and disposed
pieces that must sum to the batch exactly; any failed or disposed
piece makes the batch ``failed`` overall, so a partial clearance
cannot masquerade as a clean one. The operator who queued a batch
cannot complete it: clearance is a second pair of eyes.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.defence_common import (
    CONTAMINANTS,
    PROTOCOL_RANK,
    PROTOCOLS,
    audit,
    create_row,
    date_text,
    fetch_coded,
    parse_day,
    require_cents,
    require_pieces,
    stamp,
)
from linenloop.defence_issues import fetch_issue
from linenloop.defence_programmes import fetch_programme
from linenloop.errors import StateError, ValidationError
from linenloop.records import check_transition, record_status_change

_SELECT = (
    "SELECT x.*, u.code AS unit_code, i.code AS issue_code"
    " FROM defence_decon_batches x"
    " JOIN defence_units u ON u.id = x.unit_id"
    " JOIN defence_issues i ON i.id = x.issue_id"
)
DECON_STATUSES = ("queued", "in_process", "cleared", "failed", "cancelled")
_TRANSITIONS = {
    "queued": ("in_process", "cancelled"),
    "in_process": ("cancelled",),
    "cleared": (),
    "failed": (),
    "cancelled": (),
}


def _batched_pieces(db: Database, issue_id: int) -> int:
    """Pieces already committed to live batches for one issue."""
    row = db.query_one(
        "SELECT COALESCE(SUM(pieces),0) AS n FROM defence_decon_batches"
        " WHERE issue_id = ? AND status <> 'cancelled'",
        (issue_id,),
    )
    return int(row["n"]) if row else 0


@mutation
def add_decon_batch(
    db: Database,
    actor: str,
    code: str,
    issue_code: str,
    contaminant: str,
    protocol: str,
    pieces: int,
    cost_cents_per_piece: int = 0,
) -> Row:
    """Queue contaminated pieces from one issue for decontamination."""
    code = v.require_code(code, "decon batch code")
    issue = fetch_issue(db, issue_code)
    programme = fetch_programme(db, str(issue["programme_code"]))
    protocol = v.require_choice(protocol, PROTOCOLS, "protocol")
    required = str(programme["decon_protocol"])
    if PROTOCOL_RANK[protocol] < PROTOCOL_RANK[required]:
        raise StateError(
            f"programme {programme['code']} requires the {required} protocol; {protocol} is weaker"
        )
    pieces = require_pieces(pieces, "pieces", 1)
    available = int(issue["contaminated_pieces"]) - _batched_pieces(db, int(issue["id"]))
    if pieces > available:
        raise StateError(
            f"issue {issue_code} has {available} contaminated piece(s) not yet"
            f" batched; cannot queue {pieces}"
        )
    create_row(
        db,
        actor,
        "defence_decon_batches",
        "defence_decon_batch",
        "decon batch",
        {
            "code": code,
            "issue_id": issue["id"],
            "unit_id": issue["unit_id"],
            "contaminant": v.require_choice(contaminant, CONTAMINANTS, "contaminant"),
            "protocol": protocol,
            "pieces": pieces,
            "cost_cents_per_piece": require_cents(cost_cents_per_piece, "cost per piece"),
            "status": "queued",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "issue": issue_code, "pieces": pieces},
    )
    return get_decon_batch(db, code)


def get_decon_batch(db: Database, code: str) -> Row:
    batch = fetch_coded(db, _SELECT, code, "decon batch")
    batch["unaccounted_pieces"] = int(batch["pieces"]) - (
        int(batch["cleared"]) + int(batch["failed"]) + int(batch["disposed"])
    )
    return batch


@mutation
def set_decon_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Start processing, or cancel and free the pieces for re-batching."""
    status = v.require_choice(status, DECON_STATUSES, "status")
    batch = fetch_coded(db, _SELECT, code, "decon batch")
    check_transition(str(batch["status"]), status, _TRANSITIONS, "decon batch", code)
    record_status_change(
        db, actor, "defence_decon_batches", "defence_decon_batch", code, batch, status
    )
    return get_decon_batch(db, code)


@mutation
def complete_decon_batch(
    db: Database,
    actor: str,
    code: str,
    on: str,
    cleared: int,
    failed: int = 0,
    disposed: int = 0,
) -> Row:
    """Complete a batch with an exact cleared/failed/disposed split.

    Cost is charged per piece processed, not per piece cleared:
    the plant ran the protocol on every piece, including the ones
    that did not survive it.
    """
    batch = fetch_coded(db, _SELECT, code, "decon batch")
    if batch["status"] not in ("queued", "in_process"):
        raise StateError(f"decon batch {code} is {batch['status']}; it cannot complete")
    if actor == batch["created_by"]:
        raise StateError(
            f"decon batch {code} was queued by {actor}; clearance needs another operator"
        )
    cleared = require_pieces(cleared, "cleared pieces")
    failed = require_pieces(failed, "failed pieces")
    disposed = require_pieces(disposed, "disposed pieces")
    if cleared + failed + disposed != int(batch["pieces"]):
        raise ValidationError(
            f"cleared {cleared} + failed {failed} + disposed {disposed} must"
            f" account for all {batch['pieces']} piece(s) in batch {code}"
        )
    completed_on = parse_day(on, "completed on")
    status = "cleared" if failed == 0 and disposed == 0 else "failed"
    total_cost = int(batch["pieces"]) * int(batch["cost_cents_per_piece"])
    db.execute(
        "UPDATE defence_decon_batches SET cleared = ?, failed = ?, disposed = ?,"
        " total_cost_cents = ?, status = ?, completed_on = ?, completed_by = ?"
        " WHERE id = ?",
        (
            cleared,
            failed,
            disposed,
            total_cost,
            status,
            date_text(completed_on),
            actor,
            batch["id"],
        ),
    )
    audit(
        db,
        actor,
        "defence_decon_batch.complete",
        "defence_decon_batch",
        int(batch["id"]),
        {"code": code, "cleared": cleared, "failed": failed, "disposed": disposed},
    )
    return get_decon_batch(db, code)
