"""Tender document checklist: documents, statuses, submission gate data.

Split from :mod:`linenloop.tenders` at the checklist seam: a tender
opportunity and its document checklist change for different reasons,
and submission gating reads the checklist from here.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, NotFoundError, StateError
from linenloop.records import check_transition
from linenloop.tenders import DOC_KINDS, DOC_STATUSES, get_tender, tender_pipeline

_DOC_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "pending": ("drafted", "waived"),
    "drafted": ("reviewed", "pending", "waived"),
    "reviewed": ("submitted", "drafted", "waived"),
    "submitted": (),
    "waived": ("pending",),
}


@mutation
def add_document(
    db: Database,
    actor: str,
    code: str,
    doc_code: str,
    name: str,
    kind: str = "form",
    required: bool = True,
    owner: str = "",
    due_on: str | None = None,
) -> Row:
    tender = get_tender(db, code)
    if tender["status"] in ("won", "lost", "no_bid", "withdrawn", "expired"):
        raise StateError(f"tender {code} is {tender['status']}; its checklist is closed")
    doc_code = v.require_code(doc_code, "document code")
    if db.query_one(
        "SELECT id FROM tender_documents WHERE tender_id = ? AND doc_code = ?",
        (tender["id"], doc_code),
    ):
        raise ConflictError(f"tender {code} already has document {doc_code}")
    db.execute(
        "INSERT INTO tender_documents (tender_id, doc_code, name, kind, required, owner, due_on)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            tender["id"],
            doc_code,
            v.require_text(name, "document name"),
            v.require_choice(kind, DOC_KINDS, "document kind"),
            1 if required else 0,
            v.optional_text(owner, "owner", 100),
            v.parse_date(due_on, "due date").isoformat() if due_on else None,
        ),
    )
    db.audit(
        actor,
        "tender.document_add",
        "tender",
        int(tender["id"]),
        {"code": code, "document": doc_code},
    )
    return get_document(db, code, doc_code)


def get_document(db: Database, code: str, doc_code: str) -> Row:
    tender = get_tender(db, code)
    row = db.query_one(
        "SELECT * FROM tender_documents WHERE tender_id = ? AND doc_code = ?",
        (tender["id"], v.require_code(doc_code, "document code")),
    )
    if row is None:
        raise NotFoundError(f"tender {code} has no document {doc_code}")
    return {"tender_code": code, **row}


def list_documents(db: Database, code: str) -> list[Row]:
    tender = get_tender(db, code)
    return db.query(
        "SELECT doc_code, name, kind, required, status, owner, due_on,"
        " completed_on, note FROM tender_documents WHERE tender_id = ?"
        " ORDER BY doc_code",
        (tender["id"],),
    )


@mutation
def set_document_status(
    db: Database,
    actor: str,
    code: str,
    doc_code: str,
    status: str,
    on: str | None = None,
    note: str = "",
) -> Row:
    status = v.require_choice(status, DOC_STATUSES, "document status")
    document = get_document(db, code, doc_code)
    check_transition(str(document["status"]), status, _DOC_TRANSITIONS, "document", doc_code)
    completed = None
    if status in ("submitted", "waived"):
        completed = (v.parse_date(on, "completed date") if on else date.today()).isoformat()
    db.execute(
        "UPDATE tender_documents SET status = ?, completed_on = ?, note = ? WHERE id = ?",
        (status, completed, v.optional_text(note, "note"), document["id"]),
    )
    tender = get_tender(db, code)
    db.audit(
        actor,
        "tender.document_status",
        "tender",
        int(tender["id"]),
        {"code": code, "document": doc_code, "to": status},
    )
    return get_document(db, code, doc_code)


def checklist_summary(db: Database, code: str, as_of: str | None = None) -> Row:
    """Checklist readiness; overdue required documents are named."""
    tender = get_tender(db, code)
    today = v.parse_date(as_of, "as of") if as_of else date.today()
    documents = list_documents(db, code)
    required = [d for d in documents if d["required"]]
    done = [d for d in required if d["status"] in ("submitted", "waived")]
    overdue = [
        d["doc_code"]
        for d in required
        if d["status"] not in ("submitted", "waived")
        and d["due_on"]
        and str(d["due_on"]) < today.isoformat()
    ]
    return {
        "tender_code": code,
        "deadline_on": tender["deadline_on"],
        "days_to_deadline": (date.fromisoformat(str(tender["deadline_on"])) - today).days,
        "documents": len(documents),
        "required": len(required),
        "required_done": len(done),
        "ready_to_submit": len(done) == len(required),
        "overdue": overdue,
    }


STANDARD_DOCUMENTS = (
    ("FORM", "Tender form", "form"),
    ("PRICING", "Pricing schedule", "pricing"),
    ("METHOD", "Method statement", "method"),
    ("INSURANCE", "Insurance certificates", "insurance"),
    ("REFERENCES", "Customer references", "reference"),
    ("FINANCIALS", "Financial statements", "financial"),
)


@mutation
def add_standard_documents(
    db: Database, actor: str, code: str, due_on: str | None = None
) -> list[Row]:
    """Seed the standard checklist, skipping documents already present.

    Most tenders ask for the same six things; seeding them in one call
    means the checklist gate cannot be bypassed by forgetting to add
    the pricing schedule. Existing documents keep their status.
    """
    existing = {str(row["doc_code"]) for row in list_documents(db, code)}
    for doc_code, name, kind in STANDARD_DOCUMENTS:
        if doc_code not in existing:
            add_document(db, actor, code, doc_code, name, kind=kind, due_on=due_on)
    return list_documents(db, code)


def expiring_tenders(db: Database, within_days: int = 14, as_of: str | None = None) -> list[Row]:
    """Open tenders whose deadline falls inside the window, soonest first."""
    v.require_int(within_days, "within days", 0, 3650)
    today = v.parse_date(as_of, "as of") if as_of else date.today()
    rows = [
        row
        for row in tender_pipeline(db, today.isoformat())
        if 0 <= int(row["days_to_deadline"]) <= within_days
    ]
    for row in rows:
        row["checklist"] = checklist_summary(db, str(row["code"]), today.isoformat())
    return rows
