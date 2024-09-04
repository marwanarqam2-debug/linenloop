"""Franchise operations leaves: shared services, benchmarks, audits,
transfers, openings and the network summary, in the same group.

Also home of the group's table-driven adapters (``_mut``/``_read``/
``_args``, documented in :mod:`linenloop.cli.franchise`) so the two
CLI modules share them without a circular import.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from linenloop import franchise_audits as audits
from linenloop import franchise_network as network
from linenloop import franchise_opening as opening
from linenloop import franchise_shared as shared
from linenloop import franchise_transfers as transfers
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.errors import ValidationError
from linenloop.money import parse_cents

if TYPE_CHECKING:
    from linenloop.cli.common import ArgSpec, SubParsers


def _value(args: Args, field: str) -> Any:
    kind, _, name = field.rpartition(":")
    raw = getattr(args, name)
    if kind == "money":
        return parse_cents(raw, name.replace("_", " "))
    if kind == "money_opt":
        return parse_cents(raw, name.replace("_", " ")) if raw else None
    if kind == "opt":
        return raw or ""
    return raw


def _mut(fn: Callable[..., Any], *fields: str) -> c.Handler:
    def handle(db: Database, args: Args) -> Result:
        return fn(db, c.actor_from(args), *(_value(args, f) for f in fields)), 0

    return handle


def _read(fn: Callable[..., Any], *fields: str) -> c.Handler:
    def handle(db: Database, args: Args) -> Result:
        return fn(db, *(_value(args, f) for f in fields)), 0

    return handle


def _args(spec: str) -> tuple[ArgSpec, ...]:
    result: list[ArgSpec] = []
    for word in spec.split():
        if word == "--limit":
            result.append(c.LIMIT_ARG)
        elif not word.startswith("--"):
            result.append(word)
        elif word.endswith(":int?"):
            result.append((word[:-5], {"type": int}))
        elif word.endswith(":int"):
            result.append(c.integer(word[:-4]))
        elif word.endswith("?"):
            result.append(word[:-1])
        else:
            result.append(c.required(word))
    return tuple(result)


def _participants(text: str) -> list[tuple[str, int | None]]:
    """``AGR1,AGR2=10`` -- units only where the allocation key needs them."""
    result: list[tuple[str, int | None]] = []
    for part in text.split(","):
        code, sep, units = part.strip().partition("=")
        if not code:
            raise ValidationError(f"participants look like AGR or AGR=units: {part!r}")
        if sep:
            try:
                result.append((code, int(units)))
            except ValueError:
                raise ValidationError(f"participant units are not a number: {part!r}") from None
        else:
            result.append((code, None))
    return result


def _pool_allocate(db: Database, a: Args) -> Result:
    return shared.allocate_pool(db, c.actor_from(a), a.code, _participants(a.participants)), 0


def _findings_overdue(db: Database, a: Args) -> Result:
    rows = audits.overdue_findings(db, a.as_of, a.limit)
    return rows, 1 if rows else 0


def _checklist(db: Database, a: Args) -> Result:
    result = opening.get_opening(db, a.code, a.as_of)
    overdue = [i for i in result["items"] if i.get("overdue")]
    return result, 1 if overdue else 0


def _network_summary(db: Database, a: Args) -> Result:
    result = network.network_summary(db, a.as_of)
    negative = bool(result["arrears_count"] or result["overdue_critical_findings"])
    return result, 1 if negative else 0


def register_ops(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "pool-add": (
                "open a shared-service cost pool",
                _mut(
                    shared.add_pool,
                    "code",
                    "name",
                    "kind",
                    "period_start",
                    "period_end",
                    "money:total",
                    "allocation_key",
                ),
                _args("--code --name --kind --period-start --period-end --total --allocation-key"),
            ),
            "pool-show": (
                "one pool with its allocations",
                _read(shared.get_pool, "code"),
                _args("code"),
            ),
            "pool-allocate": (
                "allocate a pool over named agreements",
                _pool_allocate,
                _args("code --participants"),
            ),
            "pool-issue": (
                "issue a pool (allocations become payable)",
                _mut(shared.issue_pool, "code", "issued_on", "due_on"),
                _args("code --issued-on --due-on"),
            ),
            "pool-void": (
                "void an unpaid pool",
                _mut(shared.void_pool, "code", "reason"),
                _args("code --reason"),
            ),
            "benchmark-network": (
                "anonymised network quartiles for a metric",
                _read(network.benchmark_network, "metric", "period_start", "period_end"),
                _args("--metric --period-start --period-end"),
            ),
            "benchmark-for": (
                "one agreement against the network quartiles",
                _read(
                    network.benchmark_for,
                    "agreement",
                    "metric",
                    "period_start",
                    "period_end",
                ),
                _args("--agreement --metric --period-start --period-end"),
            ),
            "audit-add": (
                "schedule a compliance audit",
                _mut(
                    audits.add_audit,
                    "code",
                    "agreement",
                    "kind",
                    "scheduled_on",
                    "auditor",
                ),
                _args("--code --agreement --kind --scheduled-on --auditor"),
            ),
            "audit-show": (
                "one audit with its findings",
                _read(audits.get_audit, "code"),
                _args("code"),
            ),
            "audit-status": (
                "start, complete (score+outcome) or cancel an audit",
                _mut(
                    audits.set_audit_status,
                    "code",
                    "status",
                    "on",
                    "score_bps",
                    "outcome",
                    "opt:reason",
                ),
                _args("code --status --on --score-bps:int? --outcome? --reason?"),
            ),
            "finding-add": (
                "raise a finding with a cure period",
                _mut(
                    audits.add_finding,
                    "code",
                    "audit",
                    "severity",
                    "description",
                    "raised_on",
                    "cure_days",
                ),
                _args("--code --audit --severity --description --raised-on --cure-days:int"),
            ),
            "finding-cure": (
                "cure a finding with evidence",
                _mut(audits.cure_finding, "code", "cured_on", "evidence_ref"),
                _args("code --cured-on --evidence-ref"),
            ),
            "finding-waive": (
                "waive a minor/major finding (never critical)",
                _mut(audits.waive_finding, "code", "reason"),
                _args("code --reason"),
            ),
            "findings-overdue": (
                "open findings past cure date (exit 1 if any)",
                _findings_overdue,
                _args("--as-of --limit"),
            ),
            "transfer-add": (
                "propose transferring an agreement",
                _mut(
                    transfers.add_transfer,
                    "code",
                    "agreement",
                    "to_franchisee",
                    "proposed_on",
                    "effective_on",
                    "money:price",
                ),
                _args("--code --agreement --to-franchisee --proposed-on --effective-on --price"),
            ),
            "transfer-show": (
                "one transfer with its fee",
                _read(transfers.get_transfer, "code"),
                _args("code"),
            ),
            "transfer-status": (
                "submit or cancel a transfer",
                _mut(transfers.set_transfer_status, "code", "status", "opt:reason"),
                _args("code --status --reason?"),
            ),
            "transfer-decide": (
                "approve or reject a submitted transfer",
                _mut(
                    transfers.decide_transfer,
                    "code",
                    "decision",
                    "on",
                    "opt:reason",
                ),
                _args("code --decision --on --reason?"),
            ),
            "transfer-complete": (
                "complete an approved transfer",
                _mut(transfers.complete_transfer, "code", "on"),
                _args("code --on"),
            ),
            "opening-add": (
                "open a site-opening project with its checklist",
                _mut(
                    opening.add_opening,
                    "code",
                    "franchisee",
                    "site_name",
                    "target_open_on",
                    "agreement",
                    "territory",
                    "plant",
                ),
                _args(
                    "--code --franchisee --site-name --target-open-on "
                    "--agreement? --territory? --plant?"
                ),
            ),
            "opening-advance": (
                "advance an opening one stage (gates enforced)",
                _mut(opening.advance_opening, "code", "stage", "on", "opt:reason"),
                _args("code --stage --on --reason?"),
            ),
            "opening-checklist": (
                "opening project and checklist (exit 1 if overdue)",
                _checklist,
                _args("code --as-of"),
            ),
            "opening-item": (
                "complete or waive a checklist item",
                _mut(
                    opening.set_opening_item,
                    "code",
                    "item",
                    "status",
                    "on",
                    "opt:evidence_ref",
                    "opt:reason",
                ),
                _args("code --item --status --on --evidence-ref? --reason?"),
            ),
            "network-summary": (
                "network state at a date (exit 1 on arrears/criticals)",
                _network_summary,
                _args("--as-of"),
            ),
        },
    )
