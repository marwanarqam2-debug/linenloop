"""Compliance calendar command group (``compliance-cal``)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import compliance_calendar, compliance_evidence
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft, flag = c.required, c.integer, c.defaulted, c.flag
LIMIT = c.LIMIT_ARG


# --- compliance-cal -------------------------------------------------------


def _obligation_add(db: Database, a: Args) -> Result:
    return compliance_calendar.add_obligation(
        db,
        c.actor_from(a),
        a.code,
        a.title,
        a.category,
        a.frequency,
        a.first_due_on,
        owner_code=a.owner,
        plant_code=a.plant,
        description=a.description or "",
        source_reference=a.source_reference or "",
        lead_days=a.lead_days,
        evidence_required=not a.no_evidence,
        attestation_required=not a.no_attestation,
    ), 0


_obligation_list = c.call_handler(
    compliance_calendar.list_obligations, "status", "category", "owner", "limit"
)


def _generate(db: Database, a: Args) -> Result:
    if a.code:
        return compliance_calendar.generate_occurrences(
            db, c.actor_from(a), a.code, a.through_on
        ), 0
    return compliance_calendar.generate_all(db, c.actor_from(a), a.through_on), 0


def _occurrences(db: Database, a: Args) -> Result:
    rows = compliance_calendar.list_occurrences(db, a.status, a.obligation, a.due_before, a.limit)
    return rows, 1 if any(row["overdue"] for row in rows) else 0


def _upcoming(db: Database, a: Args) -> Result:
    rows = compliance_calendar.upcoming(db, a.as_of, a.within_days)
    return rows, 1 if any(row["overdue"] for row in rows) else 0


def _evidence_add(db: Database, a: Args) -> Result:
    return compliance_evidence.add_evidence(
        db,
        c.actor_from(a),
        a.code,
        a.occurrence,
        a.filename,
        a.sha256,
        a.size_bytes,
        a.captured_on,
        media_type=a.media_type or "",
        storage_reference=a.storage_reference or "",
        generated_document_code=a.document,
        description=a.description or "",
    ), 0


_evidence_list = c.call_handler(compliance_evidence.list_evidence, "occurrence", "limit")


def _complete(db: Database, a: Args) -> Result:
    return compliance_evidence.complete_occurrence(
        db, c.actor_from(a), a.code, a.completed_on, a.attestation or ""
    ), 0


_waive = c.call_handler(compliance_evidence.waive_occurrence, "code", "reason", actor=True)


def _overdue(db: Database, a: Args) -> Result:
    return c.negative(compliance_evidence.overdue_report(db, a.as_of))


def _summary(db: Database, a: Args) -> Result:
    rows = compliance_evidence.completion_summary(db, a.period_start, a.period_end)
    return rows, 1 if any(int(row["pending"]) for row in rows) else 0


def register(groups: SubParsers) -> None:
    g = c.add_group(groups, "compliance-cal", "compliance obligations calendar and evidence")
    c.register_table(
        g,
        {
            "obligation-add": (
                "add a generic compliance obligation",
                _obligation_add,
                c.spec(
                    "code! title! category! frequency! first-due-on! owner plant",
                    "description source-reference lead-days:int=14 no-evidence:flag",
                    "no-attestation:flag",
                ),
            ),
            "obligation-show": (
                "show one obligation",
                lambda db, a: (compliance_calendar.get_obligation(db, a.code), 0),
                c.spec("=code"),
            ),
            "obligations": (
                "list obligations",
                _obligation_list,
                c.spec("status category owner @limit"),
            ),
            "obligation-status": (
                "move an obligation to active/paused/retired",
                c.arg_status_handler(compliance_calendar.set_obligation_status),
                c.spec("=code status!"),
            ),
            "generate": (
                "generate occurrences through a date (one obligation or all active)",
                _generate,
                c.spec("through-on! code"),
            ),
            "occurrences": (
                "list occurrences (exit 1 when any listed is overdue)",
                _occurrences,
                c.spec("status obligation due-before @limit"),
            ),
            "occurrence-show": (
                "show one occurrence",
                lambda db, a: (compliance_calendar.get_occurrence(db, a.code), 0),
                c.spec("=code"),
            ),
            "upcoming": (
                "pending occurrences inside their lead window (exit 1 when overdue)",
                _upcoming,
                ("--as-of", ("--within-days", {"type": int})),
            ),
            "evidence-add": (
                "record evidence metadata (filename, hash, size) for an occurrence",
                _evidence_add,
                c.spec(
                    "code! occurrence! filename! sha256! size-bytes:int! captured-on!",
                    "media-type storage-reference document description",
                ),
            ),
            "evidence": (
                "list evidence metadata records",
                _evidence_list,
                c.spec("occurrence @limit"),
            ),
            "complete": (
                "complete an occurrence (evidence/attestation enforced)",
                _complete,
                c.spec("=code completed-on! attestation"),
            ),
            "waive": ("waive an occurrence with a reason", _waive, c.spec("=code reason!")),
            "overdue": ("overdue occurrences (exit 1 when any)", _overdue, c.spec("as-of")),
            "summary": (
                "per-obligation completion summary (exit 1 when any pending)",
                _summary,
                c.spec("period-start! period-end!"),
            ),
        },
    )
