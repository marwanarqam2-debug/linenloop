"""Tender opportunities: bid/no-bid scoring and the document checklist.

A tender is an opportunity with a deadline, not a contract: it may
belong to an existing customer or to a prospect we have never served,
so ``customer_id`` is optional and ``prospect_name`` carries the name
either way. Bid/no-bid is a weighted score over named criteria --
weights must sum to 10000 bps before a decision is taken, because a
score over half-weighted criteria is a number looking for authority.
The decision threshold is stated, not implied: at or above
:data:`BID_THRESHOLD_BPS` the recommendation is to bid. A human may
override, but the override is recorded as the decision with the score
beside it, so overrides stay visible in win/loss analysis.

Submission is gated on the checklist: every required document must be
submitted or waived before the tender can move to ``submitted``. That
is the one gate that matters at 23:55 on deadline day.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.records import check_transition, list_coded, record_status_change
from linenloop.tenders_common import fetch_coded, new_coded, optional_customer_id

SECTORS = ("hotel", "hospital", "restaurant", "spa", "care_home", "public", "other")
STATUSES = (
    "identified",
    "qualifying",
    "preparing",
    "submitted",
    "shortlisted",
    "won",
    "lost",
    "no_bid",
    "withdrawn",
    "expired",
)
CRITERIA = (
    "strategic_fit",
    "margin_potential",
    "capacity",
    "incumbency",
    "relationship",
    "delivery_risk",
    "payment_risk",
    "competition",
)
DOC_KINDS = ("form", "pricing", "method", "insurance", "reference", "financial", "other")
DOC_STATUSES = ("pending", "drafted", "reviewed", "submitted", "waived")
BID_THRESHOLD_BPS = 6000
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "identified": ("qualifying", "no_bid", "withdrawn", "expired"),
    "qualifying": ("preparing", "no_bid", "withdrawn", "expired"),
    "preparing": ("submitted", "no_bid", "withdrawn", "expired"),
    "submitted": ("shortlisted", "won", "lost", "withdrawn"),
    "shortlisted": ("won", "lost", "withdrawn"),
    "won": (),
    "lost": (),
    "no_bid": (),
    "withdrawn": (),
    "expired": (),
}
_DOC_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "pending": ("drafted", "waived"),
    "drafted": ("reviewed", "pending", "waived"),
    "reviewed": ("submitted", "drafted", "waived"),
    "submitted": (),
    "waived": ("pending",),
}
_SELECT = (
    "SELECT t.*, cu.code AS customer_code FROM tender_opportunities t"
    " LEFT JOIN customers cu ON cu.id = t.customer_id WHERE t.code = ?"
)


@mutation
def add_tender(
    db: Database,
    actor: str,
    code: str,
    title: str,
    deadline_on: str,
    customer_code: str | None = None,
    prospect_name: str = "",
    sector: str = "hotel",
    estimated_annual_value_cents: int = 0,
    estimated_pieces: int = 0,
    term_months: int = 36,
    incumbent: str = "",
    source: str = "",
    owner: str = "",
) -> Row:
    code = new_coded(db, "tender_opportunities", code, "tender", "tender code")
    customer_id = optional_customer_id(db, customer_code)
    prospect = v.optional_text(prospect_name, "prospect name")
    if customer_id is None and not prospect:
        raise ValidationError("a tender needs a customer or a prospect name")
    cursor = db.execute(
        "INSERT INTO tender_opportunities (code, customer_id, prospect_name, title,"
        " sector, estimated_annual_value_cents, estimated_pieces, term_months,"
        " deadline_on, incumbent, source, owner, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            customer_id,
            prospect,
            v.require_text(title, "title"),
            v.require_choice(sector, SECTORS, "sector"),
            v.require_int(estimated_annual_value_cents, "estimated annual value", minimum=0),
            v.require_int(estimated_pieces, "estimated pieces", minimum=0),
            v.require_int(term_months, "term months", 1, 240),
            v.parse_date(deadline_on, "deadline").isoformat(),
            v.optional_text(incumbent, "incumbent"),
            v.optional_text(source, "source"),
            v.optional_text(owner, "owner", 100),
            utc_now(),
        ),
    )
    db.audit(actor, "tender.add", "tender", int(cursor.lastrowid or 0), {"code": code})
    return get_tender(db, code)


def get_tender(db: Database, code: str) -> Row:
    return fetch_coded(db, _SELECT, code, "tender", "tender code")


def list_tenders(
    db: Database, status: str | None = None, sector: str | None = None, limit: int = 500
) -> list[Row]:
    if status is not None:
        status = v.require_choice(status, STATUSES, "status")
    if sector is not None:
        sector = v.require_choice(sector, SECTORS, "sector")
    return list_coded(db, "tender_opportunities", limit, ("status", status), ("sector", sector))


@mutation
def set_tender_status(
    db: Database, actor: str, code: str, status: str, on: str | None = None
) -> Row:
    """Move a tender; submission and outcomes have their own gates."""
    status = v.require_choice(status, STATUSES, "status")
    tender = get_tender(db, code)
    check_transition(str(tender["status"]), status, _TRANSITIONS, "tender", code)
    if status in ("won", "lost"):
        raise StateError("record the outcome so win/loss analysis has its evidence")
    if status == "submitted":
        outstanding = [
            d["doc_code"]
            for d in list_documents(db, code)
            if d["required"] and d["status"] not in ("submitted", "waived")
        ]
        if outstanding:
            raise StateError(
                f"tender {code} has required documents outstanding: {', '.join(outstanding)}"
            )
        if tender["bid_decision"] != "bid":
            raise StateError(f"tender {code} has no bid decision; decide before submitting")
    record_status_change(db, actor, "tender_opportunities", "tender", code, tender, status)
    if status == "submitted":
        day = v.parse_date(on, "submitted date") if on else date.today()
        db.execute(
            "UPDATE tender_opportunities SET submitted_on = ? WHERE id = ?",
            (day.isoformat(), tender["id"]),
        )
    return get_tender(db, code)


@mutation
def score_tender(
    db: Database,
    actor: str,
    code: str,
    criterion: str,
    weight_bps: int,
    score: int,
    rationale: str = "",
) -> Row:
    """Score one bid/no-bid criterion (0-100) at a stated weight."""
    tender = get_tender(db, code)
    if tender["status"] not in ("identified", "qualifying"):
        raise StateError(f"tender {code} is {tender['status']}; scoring closes at preparing")
    criterion = v.require_choice(criterion, CRITERIA, "criterion")
    v.require_int(weight_bps, "weight basis points", 1, 10000)
    v.require_int(score, "score", 0, 100)
    db.execute(
        "INSERT INTO tender_scores (tender_id, criterion, weight_bps, score, rationale,"
        " actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(tender_id, criterion) DO UPDATE SET weight_bps = excluded.weight_bps,"
        " score = excluded.score, rationale = excluded.rationale, actor = excluded.actor",
        (
            tender["id"],
            criterion,
            weight_bps,
            score,
            v.optional_text(rationale, "rationale", 1000),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "tender.score",
        "tender",
        int(tender["id"]),
        {"code": code, "criterion": criterion, "score": score},
    )
    return bid_assessment(db, code)


def list_scores(db: Database, code: str) -> list[Row]:
    tender = get_tender(db, code)
    return db.query(
        "SELECT criterion, weight_bps, score, rationale, actor, created_at"
        " FROM tender_scores WHERE tender_id = ? ORDER BY criterion",
        (tender["id"],),
    )


def bid_assessment(db: Database, code: str) -> Row:
    """Weighted bid score; incomplete weights are reported, not hidden."""
    tender = get_tender(db, code)
    scores = list_scores(db, code)
    weight_total = sum(int(row["weight_bps"]) for row in scores)
    weighted = sum(int(row["weight_bps"]) * int(row["score"]) for row in scores)
    # Score is 0-100 and weights are bps, so weighted/100 is bps of 100.
    score_bps = weighted // 100 if weight_total == 10000 else None
    return {
        "tender_code": code,
        "status": tender["status"],
        "criteria_scored": len(scores),
        "weight_total_bps": weight_total,
        "weights_complete": weight_total == 10000,
        "bid_score_bps": score_bps,
        "threshold_bps": BID_THRESHOLD_BPS,
        "recommendation": (
            "bid"
            if score_bps is not None and score_bps >= BID_THRESHOLD_BPS
            else "no_bid"
            if score_bps is not None
            else "undecided"
        ),
        "decision": tender["bid_decision"] or None,
        "scores": scores,
    }


@mutation
def decide_bid(db: Database, actor: str, code: str, decision: str) -> Row:
    """Record bid/no-bid; complete weights are a precondition, always."""
    decision = v.require_choice(decision, ("bid", "no_bid"), "decision")
    tender = get_tender(db, code)
    if tender["status"] not in ("identified", "qualifying"):
        raise StateError(f"tender {code} is {tender['status']}; the bid decision is closed")
    assessment = bid_assessment(db, code)
    if not assessment["weights_complete"]:
        raise StateError(
            f"tender {code} weights sum to {assessment['weight_total_bps']} bps, not 10000"
        )
    override = decision != assessment["recommendation"]
    db.execute(
        "UPDATE tender_opportunities SET bid_decision = ?, bid_score_bps = ?,"
        " status = ? WHERE id = ?",
        (
            decision,
            assessment["bid_score_bps"],
            "preparing" if decision == "bid" else "no_bid",
            tender["id"],
        ),
    )
    db.audit(
        actor,
        "tender.decide",
        "tender",
        int(tender["id"]),
        {
            "code": code,
            "decision": decision,
            "score_bps": assessment["bid_score_bps"],
            "override": override,
        },
    )
    return {
        **get_tender(db, code),
        "override": override,
        "recommendation": assessment["recommendation"],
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


def tender_pipeline(db: Database, as_of: str | None = None) -> list[Row]:
    """Open tenders by deadline with value at stake and readiness."""
    today = v.parse_date(as_of, "as of") if as_of else date.today()
    rows = db.query(
        "SELECT t.code, t.title, t.status, t.sector, t.deadline_on,"
        " t.estimated_annual_value_cents, t.bid_score_bps, cu.code AS customer_code,"
        " t.prospect_name FROM tender_opportunities t"
        " LEFT JOIN customers cu ON cu.id = t.customer_id"
        " WHERE t.status IN ('identified', 'qualifying', 'preparing', 'submitted',"
        " 'shortlisted') ORDER BY t.deadline_on, t.code"
    )
    for row in rows:
        row["days_to_deadline"] = (date.fromisoformat(str(row["deadline_on"])) - today).days
        row["overdue_deadline"] = row["days_to_deadline"] < 0
    return rows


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
