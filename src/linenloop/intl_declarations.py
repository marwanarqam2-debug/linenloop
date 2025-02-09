"""Customs declarations for cross-border transfers.

A declaration snapshots its transfer's declared value, duty and line
count at creation, so what was filed can be compared with what the
transfer says forever after. It moves draft -> filed -> accepted or
held or rejected, and held/accepted -> released. Filing needs a
broker reference; accepting or releasing is segregated from filing
(the filer cannot clear their own declaration). A rejected
declaration stays on record and a fresh one may be created; at most
one live (non-rejected) declaration exists per transfer.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.intl_common import (
    audit,
    create_row,
    get_row,
    insert_line,
    list_rows,
    stamp,
)
from linenloop.intl_transfers import get_transfer
from linenloop.records import check_transition

_SELECT = (
    "SELECT x.*, t.code AS transfer_code, t.status AS transfer_status,"
    " oc.code AS origin_country_code, dc.code AS dest_country_code"
    " FROM intl_customs_declarations x"
    " JOIN intl_transfers t ON t.id = x.transfer_id"
    " JOIN intl_countries oc ON oc.id = t.origin_country_id"
    " JOIN intl_countries dc ON dc.id = t.dest_country_id"
)
STATUSES = ("draft", "filed", "accepted", "held", "released", "rejected")
TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("filed",),
    "filed": ("accepted", "held", "rejected"),
    "accepted": ("released",),
    "held": ("released", "rejected"),
    "released": (),
    "rejected": (),
}
OUTCOMES = ("filed", "accepted", "held", "released", "rejected")


@mutation
def create_declaration(db: Database, actor: str, code: str, transfer_code: str) -> Row:
    code = v.require_code(code, "declaration code")
    transfer = get_transfer(db, transfer_code)
    if transfer["status"] in ("draft", "cancelled"):
        raise StateError(
            f"transfer {transfer_code} is {transfer['status']};"
            " declare and price it before a customs declaration"
        )
    live = db.query_one(
        "SELECT code FROM intl_customs_declarations WHERE transfer_id = ? AND status <> 'rejected'",
        (transfer["id"],),
    )
    if live:
        raise ConflictError(f"transfer {transfer_code} already has live declaration {live['code']}")
    create_row(
        db,
        actor,
        "intl_customs_declarations",
        "intl_declaration",
        "customs declaration",
        {
            "code": code,
            "transfer_id": int(transfer["id"]),
            "status": "draft",
            "declared_cents": int(transfer["declared_cents"]),
            "duty_cents": int(transfer["duty_cents"]),
            "lines_count": len(transfer["lines"]),
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "transfer": transfer_code},
    )
    return get_declaration(db, code)


def get_declaration(db: Database, code: str) -> Row:
    row = get_row(db, _SELECT, code, "customs declaration")
    row["events"] = db.query(
        "SELECT from_status, to_status, actor, on_date, note"
        " FROM intl_declaration_events WHERE declaration_id = ? ORDER BY id",
        (row["id"],),
    )
    transfer = db.query_one(
        "SELECT declared_cents, duty_cents FROM intl_transfers WHERE id = ?",
        (row["transfer_id"],),
    )
    row["matches_transfer"] = bool(
        transfer
        and int(transfer["declared_cents"]) == int(row["declared_cents"])
        and int(transfer["duty_cents"]) == int(row["duty_cents"])
    )
    return row


def list_declarations(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, STATUSES)
    return list_rows(db, _SELECT, "x.code", limit, ("x.status", cleaned))


@mutation
def decide_declaration(
    db: Database,
    actor: str,
    code: str,
    outcome: str,
    on: str,
    broker_ref: str = "",
    note: str = "",
) -> Row:
    """File, accept, hold, release or reject a declaration.

    Filing stamps the broker reference and filer. Accepting and
    releasing are segregated: the actor who filed cannot be the
    actor who clears. Holding and rejecting need a stated reason so
    the compliance report can name why goods are stuck.
    """
    declaration = get_declaration(db, code)
    cleaned = v.require_choice(outcome, OUTCOMES, "declaration outcome")
    check_transition(str(declaration["status"]), cleaned, TRANSITIONS, "customs declaration", code)
    when = v.parse_date(on, "decision date")
    if cleaned == "filed":
        broker = v.require_text(broker_ref, "broker reference")
        transfer = get_transfer(db, str(declaration["transfer_code"]))
        if when > date.fromisoformat(str(transfer["ship_on"])):
            raise StateError(
                f"declaration {code} cannot be filed on {when} after"
                f" transfer {transfer['code']} ships {transfer['ship_on']}"
            )
        if not declaration["matches_transfer"]:
            raise StateError(
                f"declaration {code} no longer matches its transfer totals;"
                " recreate it before filing"
            )
        db.execute(
            "UPDATE intl_customs_declarations SET status = 'filed', broker_ref = ?,"
            " filed_by = ?, filed_on = ? WHERE id = ?",
            (broker, actor, when.isoformat(), declaration["id"]),
        )
    else:
        if cleaned in ("accepted", "released") and actor == declaration["filed_by"]:
            raise StateError(
                f"declaration {code} was filed by {actor};"
                " acceptance or release needs a different actor"
            )
        if cleaned in ("held", "rejected") and not note.strip():
            raise ValidationError(f"a {cleaned} declaration needs a reason in the note")
        if declaration["filed_on"] and when < date.fromisoformat(str(declaration["filed_on"])):
            raise StateError(
                f"declaration {code} cannot be {cleaned} on {when}"
                f" before it was filed {declaration['filed_on']}"
            )
        db.execute(
            "UPDATE intl_customs_declarations SET status = ?, decided_by = ?,"
            " decided_on = ?, decision_note = ? WHERE id = ?",
            (cleaned, actor, when.isoformat(), v.optional_text(note, "note"), declaration["id"]),
        )
    insert_line(
        db,
        "intl_declaration_events",
        {
            "declaration_id": int(declaration["id"]),
            "from_status": str(declaration["status"]),
            "to_status": cleaned,
            "actor": actor,
            "on_date": when.isoformat(),
            "note": v.optional_text(note, "note"),
            "created_at": stamp(),
        },
    )
    audit(
        db,
        actor,
        "intl_declaration.status",
        "intl_declaration",
        int(declaration["id"]),
        {"code": code, "from": declaration["status"], "to": cleaned},
    )
    return get_declaration(db, code)
