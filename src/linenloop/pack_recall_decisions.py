"""Recall decisions: dispositions, containment and closure.

Each recalled pack is decided exactly once and moves to match the
decision; containment waits until no pack at a customer is
undecided, and closure waits for every line, with a second pair of
eyes for high and critical recalls.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.healthcare_common import checked_moment, count_rows, set_pack_status, update_row
from linenloop.pack_recalls import DISPOSITIONS, get_recall
from linenloop.sterile_packs import get_pack

_DECIDED = ("returned", "destroyed", "reprocessed", "confirmed_used", "waived")


@mutation
def record_recall_disposition(
    db: Database,
    actor: str,
    recall_code: str,
    pack_code: str,
    disposition: str,
    decided_at: str,
    note: str = "",
) -> Row:
    """Decide one recalled pack; the pack moves to match the decision."""
    disposition = v.require_choice(disposition, DISPOSITIONS, "disposition")
    recall = get_recall(db, recall_code)
    if recall["status"] == "closed":
        raise StateError(f"recall {recall_code} is closed")
    pack = get_pack(db, pack_code)
    line = db.query_one(
        "SELECT * FROM recall_lines WHERE recall_id = ? AND pack_id = ?",
        (recall["id"], pack["id"]),
    )
    if line is None:
        raise NotFoundError(f"pack {pack_code} is not on recall {recall_code}")
    if line["disposition"] in _DECIDED:
        raise StateError(f"pack {pack_code} already decided as {line['disposition']}")
    if disposition == "confirmed_used" and pack["status"] != "opened":
        raise ConflictError(
            f"pack {pack_code} is {pack['status']}; only opened packs can be confirmed used"
        )
    if disposition == "waived" and not note.strip():
        raise ValidationError("a waived recall line needs a note")
    effects: dict[str, tuple[str, dict[str, object]]] = {
        "returned": (
            "quarantined",
            {
                "holder_customer_id": None,
                "holder_site_id": None,
                "quarantine_reason": f"recall {recall_code}",
            },
        ),
        "destroyed": ("retired", {"holder_customer_id": None, "holder_site_id": None}),
        "reprocessed": (
            "assembled",
            {
                "sterilised_at": None,
                "expires_on": None,
                "holder_customer_id": None,
                "holder_site_id": None,
            },
        ),
        "waived": ("quarantined", {"quarantine_reason": f"recall {recall_code} waived"}),
    }
    if disposition in effects and pack["status"] != "opened":
        target, extra = effects[disposition]
        set_pack_status(
            db,
            actor,
            pack,
            f"recall_{disposition}",
            target,
            decided_at,
            extra=extra,
            detail=note,
            reference=recall_code,
        )
    db.execute(
        "UPDATE recall_lines SET disposition = ?, disposition_note = ?,"
        " decided_by = ?, decided_at = ? WHERE recall_id = ? AND pack_id = ?",
        (
            disposition,
            v.optional_text(note, "note", 500),
            actor,
            checked_moment(decided_at, "decided at"),
            recall["id"],
            pack["id"],
        ),
    )
    db.audit(
        actor,
        "recall.disposition",
        "pack_recall",
        int(recall["id"]),
        {"code": recall_code, "pack": pack_code, "disposition": disposition},
    )
    return get_recall(db, recall_code)


@mutation
def contain_recall(db: Database, actor: str, code: str, contained_at: str) -> Row:
    """Mark contained once no issued/opened pack is still undecided."""
    recall = get_recall(db, code)
    if recall["status"] != "open":
        raise StateError(f"recall {code} is {recall['status']}, not open")
    exposed = count_rows(
        db,
        "SELECT COUNT(*) AS n FROM recall_lines l"
        " JOIN sterile_packs p ON p.id = l.pack_id"
        " WHERE l.recall_id = ? AND l.disposition IN ('pending', 'not_found')"
        " AND p.holder_customer_id IS NOT NULL",
        (recall["id"],),
    )
    if exposed:
        raise ConflictError(f"recall {code} still has {exposed} undecided pack(s) at customers")
    update_row(
        db,
        "pack_recalls",
        int(recall["id"]),
        {
            "status": "contained",
            "contained_at": checked_moment(contained_at, "contained at"),
        },
    )
    db.audit(actor, "recall.contain", "pack_recall", int(recall["id"]), {"code": code})
    return get_recall(db, code)


@mutation
def close_recall(db: Database, actor: str, code: str, closed_at: str) -> Row:
    recall = get_recall(db, code)
    if recall["status"] == "closed":
        raise StateError(f"recall {code} is already closed")
    if int(recall["undecided_lines"]):
        raise ConflictError(
            f"recall {code} has {recall['undecided_lines']} undecided line(s);"
            " pending and not_found packs block closure"
        )
    if recall["severity"] in ("high", "critical") and actor == recall["initiated_by"]:
        raise ConflictError(f"a {recall['severity']} recall cannot be closed by its initiator")
    update_row(
        db,
        "pack_recalls",
        int(recall["id"]),
        {
            "status": "closed",
            "closed_by": actor,
            "closed_at": checked_moment(closed_at, "closed at"),
        },
    )
    db.audit(actor, "recall.close", "pack_recall", int(recall["id"]), {"code": code})
    return get_recall(db, code)
