"""Interchange and receivables command groups.

CSV files per entity, LLX1 fixed-format EDI documents, invoicing runs,
credit notes, dunning and customer payment allocation.
"""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING, Any

from linenloop import billing_runs, csv_interchange, edi_export, receivables
from linenloop.cli import common as c
from linenloop.db import Database
from linenloop.errors import ValidationError
from linenloop.money import parse_cents

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers


def _register_csv(groups: SubParsers) -> None:
    group = c.add_group(groups, "csv", "CSV import and export per entity")

    def export(db: Database, a: argparse.Namespace) -> tuple[Any, int]:
        path = csv_interchange.write_csv_export(db, a.entity, a.path)
        return {"entity": a.entity, "path": str(path)}, 0

    def import_(db: Database, a: argparse.Namespace) -> tuple[Any, int]:
        result = csv_interchange.import_csv(
            db, c.actor_from(a), a.entity, a.path, dry_run=a.dry_run
        )
        return result, 1 if result["failures"] else 0

    c.leaf(group, "export", "export one entity to CSV", export, "entity", "path")
    c.leaf(
        group,
        "import",
        "import one entity from CSV",
        import_,
        "entity",
        "path",
        c.flag("--dry-run", "validate without applying"),
    )
    c.leaf(
        group,
        "entities",
        "list CSV entities and columns",
        lambda db, a: (
            [
                {
                    "entity": spec.name,
                    "importable": spec.importable,
                    "columns": ",".join(spec.header),
                }
                for spec in csv_interchange.ENTITIES.values()
            ],
            0,
        ),
    )


def _register_edi(groups: SubParsers) -> None:
    group = c.add_group(groups, "edi", "LLX1 fixed-format interchange files")

    def export(db: Database, a: argparse.Namespace) -> tuple[Any, int]:
        deliveries = [code for code in (a.deliveries or "").split(",") if code]
        invoices = [code for code in (a.invoices or "").split(",") if code]
        if not deliveries and not invoices:
            raise ValidationError("name at least one --deliveries or --invoices code")
        path = edi_export.write_edi_export(
            db,
            a.path,
            edi_export.ExportRequest(a.sender, a.receiver, a.on, a.control, deliveries, invoices),
        )
        return {"path": str(path), "documents": len(deliveries) + len(invoices)}, 0

    def parse(db: Database, a: argparse.Namespace) -> tuple[Any, int]:
        interchange = edi_export.parse_edi_file(a.path)
        return {
            "sender": interchange.sender,
            "receiver": interchange.receiver,
            "created_on": interchange.created_on,
            "control": interchange.control,
            "documents": [
                {
                    "kind": document.kind,
                    "code": document.header.get("code"),
                    "lines": len(document.lines),
                }
                for document in interchange.documents
            ],
            "control_total_cents": interchange.control_total_cents,
        }, 0

    c.leaf(
        group,
        "export",
        "write deliveries/invoices as an LLX1 file",
        export,
        "path",
        c.required("--sender"),
        c.required("--receiver"),
        c.required("--on"),
        c.integer("--control"),
        "--deliveries",
        "--invoices",
    )
    c.leaf(group, "parse", "parse and verify an LLX1 file", parse, "path")


def _register_runs(groups: SubParsers) -> None:
    group = c.add_group(groups, "invoice-run", "batch invoicing with approval")
    c.leaf(
        group,
        "create",
        "create an invoicing run for a period",
        lambda db, a: (
            billing_runs.create_run(
                db, c.actor_from(a), a.code, a.period_start, a.period_end, a.tax_rate_bps
            ),
            0,
        ),
        c.required("--code"),
        c.required("--period-start"),
        c.required("--period-end"),
        c.integer("--tax-rate-bps", 0),
    )
    c.leaf(group, "list", "list invoicing runs", lambda db, a: (billing_runs.list_runs(db), 0))
    c.leaf(
        group,
        "show",
        "show an invoicing run",
        lambda db, a: (billing_runs.get_run(db, a.code), 0),
        "code",
    )
    c.leaf(
        group,
        "candidates",
        "preview billable customers in the run",
        lambda db, a: (billing_runs.run_candidates(db, a.code), 0),
        "code",
    )

    def generate(db: Database, a: argparse.Namespace) -> tuple[Any, int]:
        result = billing_runs.generate_run(db, c.actor_from(a), a.code)
        return result, 1 if result["skipped"] else 0

    c.leaf(group, "generate", "draft invoices for the run", generate, "code")
    c.leaf(
        group,
        "approve",
        "approve a generated run (second person)",
        c.code_handler(billing_runs.approve_run),
        "code",
    )
    c.leaf(
        group,
        "issue",
        "issue every approved invoice in the run",
        lambda db, a: (billing_runs.issue_run(db, c.actor_from(a), a.code, a.on), 0),
        "code",
        c.required("--on"),
    )
    c.leaf(
        group,
        "cancel",
        "cancel a run and void its drafts",
        c.code_handler(billing_runs.cancel_run),
        "code",
    )
    c.leaf(
        group,
        "invoices",
        "list invoices in a run",
        lambda db, a: (billing_runs.run_invoices(db, a.code), 0),
        "code",
    )


def _register_receivables(groups: SubParsers) -> None:
    notes = c.add_group(groups, "credit-note", "credit notes against invoices")
    c.leaf(
        notes,
        "issue",
        "issue a credit note",
        lambda db, a: (
            receivables.issue_credit_note(
                db,
                c.actor_from(a),
                a.code,
                a.invoice,
                parse_cents(a.amount, "amount"),
                a.reason,
            ),
            0,
        ),
        c.required("--code"),
        c.required("--invoice"),
        c.required("--amount"),
        c.required("--reason"),
    )
    c.leaf(
        notes,
        "list",
        "list credit notes",
        lambda db, a: (receivables.list_credit_notes(db, a.invoice), 0),
        "--invoice",
    )
    c.leaf(
        notes, "void", "void a credit note", c.code_handler(receivables.void_credit_note), "code"
    )

    dunning = c.add_group(groups, "dunning", "overdue escalation")
    c.leaf(
        dunning,
        "run",
        "escalate overdue invoices as of a date",
        lambda db, a: (receivables.run_dunning(db, c.actor_from(a), a.as_of), 0),
        c.required("--as-of"),
    )
    c.leaf(
        dunning,
        "history",
        "dunning history for an invoice",
        lambda db, a: (receivables.dunning_history(db, a.invoice), 0),
        "invoice",
    )
    c.leaf(
        dunning,
        "ageing",
        "aged receivables summary",
        lambda db, a: (receivables.receivables_summary(db, a.as_of), 0),
        c.required("--as-of"),
    )

    payments = c.add_group(groups, "payment", "customer payments and allocation")

    def record(db: Database, a: argparse.Namespace) -> tuple[Any, int]:
        allocations = None
        if a.allocate:
            allocations = {}
            for part in a.allocate.split(","):
                code, _, amount = part.partition("=")
                if not code.strip() or not amount.strip():
                    raise ValidationError(f"allocations look like INV=12.50: {part!r}")
                allocations[code.strip()] = parse_cents(amount, "allocation")
        return receivables.record_customer_payment(
            db,
            c.actor_from(a),
            a.code,
            a.customer,
            parse_cents(a.amount, "amount"),
            a.method,
            a.on,
            reference=a.reference or "",
            allocations=allocations,
        ), 0

    c.leaf(
        payments,
        "record",
        "record and allocate a customer payment",
        record,
        c.required("--code"),
        c.required("--customer"),
        c.required("--amount"),
        c.required("--method"),
        c.required("--on"),
        "--reference",
        "--allocate",
    )
    c.leaf(
        payments,
        "show",
        "show a customer payment and its allocations",
        lambda db, a: (receivables.get_customer_payment(db, a.code), 0),
        "code",
    )
    c.leaf(
        payments,
        "credit",
        "unallocated credit for a customer",
        lambda db, a: (
            {
                "customer": a.customer,
                "credit_cents": receivables.customer_credit_cents(db, a.customer),
            },
            0,
        ),
        "customer",
    )


def register(groups: SubParsers) -> None:
    _register_csv(groups)
    _register_edi(groups)
    _register_runs(groups)
    _register_receivables(groups)
