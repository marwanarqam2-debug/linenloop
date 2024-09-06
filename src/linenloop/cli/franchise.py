"""Franchise command group: parties, agreements, grants, royalties.

Money arguments are decimal strings parsed exactly to cents; rates
are integer basis points; dates are explicit wherever a figure
depends on them. Exit 1 is the negative answer: grant conflicts,
arrears, overdue findings, a network summary with money or critical
findings outstanding. Exit 2 is unusable input, as usual.

Leaves are table-driven: ``_mut``/``_read`` adapt a domain call from
its argument field names (``money:`` parses cents, ``opt:`` blanks a
missing optional, ``money_opt:`` parses or passes None), and
``_args`` builds argument specs from a compact string (``--code``
required, ``--status?`` optional, ``--cure-days:int`` integer,
``--score-bps:int?`` optional integer, bare words positional).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import franchise_agreements as agreements
from linenloop import franchise_fund as fund
from linenloop import franchise_grants as grants
from linenloop import franchise_lifecycle as lifecycle
from linenloop import franchise_payments as payments
from linenloop import franchise_royalties as royalties
from linenloop import franchisees
from linenloop.cli import common as c
from linenloop.cli import franchise_ops
from linenloop.cli.common import Args, Result
from linenloop.cli.franchise_ops import _args, _mut, _read
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers


def _grant_conflicts(db: Database, a: Args) -> Result:
    rows = grants.grant_conflicts(
        db, a.territory, a.agreement, a.exclusivity, a.starts_on, a.ends_on
    )
    return rows, 1 if rows else 0


def _arrears(db: Database, a: Args) -> Result:
    result = payments.arrears(db, a.as_of)
    return result, 1 if result["arrears_count"] else 0


def _register_parties(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "franchisee-add": (
                "register a franchisee (prospect)",
                _mut(
                    franchisees.add_franchisee,
                    "code",
                    "name",
                    "legal_name",
                    "entity_kind",
                    "opt:contact_email",
                    "opt:registration_ref",
                ),
                _args(
                    "--code --name --legal-name --entity-kind --contact-email? --registration-ref?"
                ),
            ),
            "franchisee-list": (
                "franchisees by status",
                _read(franchisees.list_franchisees, "status", "limit"),
                _args("--status? --limit"),
            ),
            "franchisee-show": (
                "one franchisee with live counts",
                _read(franchisees.get_franchisee, "code"),
                _args("code"),
            ),
            "franchisee-status": (
                "activate, suspend or exit a franchisee",
                _mut(franchisees.set_franchisee_status, "code", "status"),
                _args("code --status"),
            ),
            "agreement-add": (
                "draft a franchise agreement (every term explicit)",
                _mut(
                    agreements.add_agreement,
                    "code",
                    "franchisee",
                    "starts_on",
                    "ends_on",
                    "royalty_bps",
                    "marketing_bps",
                    "money:minimum_royalty",
                    "revenue_base",
                    "money:initial_fee",
                    "renewal_term_months",
                    "notice_days",
                    "cure_days",
                    "transfer_fee_bps",
                ),
                _args(
                    "--code --franchisee --starts-on --ends-on "
                    "--royalty-bps:int --marketing-bps:int --minimum-royalty "
                    "--revenue-base --initial-fee --renewal-term-months:int "
                    "--notice-days:int --cure-days:int --transfer-fee-bps:int"
                ),
            ),
            "agreement-list": (
                "agreements by status/franchisee",
                _read(agreements.list_agreements, "status", "franchisee", "limit"),
                _args("--status? --franchisee? --limit"),
            ),
            "agreement-show": (
                "one agreement with its terms",
                _read(agreements.get_agreement, "code"),
                _args("code"),
            ),
            "agreement-activate": (
                "sign and activate a draft agreement",
                _mut(agreements.activate_agreement, "code", "signed_on"),
                _args("code --signed-on"),
            ),
            "agreement-status": (
                "suspend, resume or expire an agreement",
                _mut(agreements.set_agreement_status, "code", "status", "on"),
                _args("code --status --on"),
            ),
            "agreement-renew": (
                "draft the renewal term inside the notice window",
                _mut(
                    lifecycle.renew_agreement,
                    "code",
                    "new_code",
                    "on",
                    "royalty_bps",
                    "marketing_bps",
                    "money_opt:minimum_royalty",
                ),
                _args(
                    "code --new-code --on --royalty-bps:int? "
                    "--marketing-bps:int? --minimum-royalty?"
                ),
            ),
            "agreement-terminate": (
                "terminate for cause, without cause or mutually",
                _mut(
                    lifecycle.terminate_agreement,
                    "code",
                    "kind",
                    "notice_given_on",
                    "effective_on",
                    "reason",
                ),
                _args("code --kind --notice-given-on --effective-on --reason"),
            ),
        },
    )


def _register_grants(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "grant-add": (
                "grant a territory (exclusive or shared)",
                _mut(
                    grants.add_grant,
                    "code",
                    "agreement",
                    "territory",
                    "exclusivity",
                    "starts_on",
                    "ends_on",
                ),
                _args("--code --agreement --territory --exclusivity --starts-on --ends-on"),
            ),
            "grant-list": (
                "territory grants by status/territory/agreement",
                _read(grants.list_grants, "status", "territory", "agreement", "limit"),
                _args("--status? --territory? --agreement? --limit"),
            ),
            "grant-end": (
                "end a territory grant early",
                _mut(grants.end_grant, "code", "ended_on", "reason"),
                _args("code --ended-on --reason"),
            ),
            "grant-conflict-check": (
                "dry-run a grant (exit 1 on conflict)",
                _grant_conflicts,
                _args("--territory --agreement --exclusivity --starts-on --ends-on"),
            ),
            "plant-assign": (
                "assign a plant to a franchise operator",
                _mut(
                    grants.assign_plant,
                    "code",
                    "agreement",
                    "plant",
                    "starts_on",
                    "ends_on",
                ),
                _args("--code --agreement --plant --starts-on --ends-on"),
            ),
            "plant-assignments": (
                "plant assignments by status/plant/agreement",
                _read(grants.list_assignments, "status", "plant", "agreement", "limit"),
                _args("--status? --plant? --agreement? --limit"),
            ),
            "plant-unassign": (
                "end a plant assignment early",
                _mut(grants.end_assignment, "code", "ended_on", "reason"),
                _args("code --ended-on --reason"),
            ),
        },
    )


def _register_money(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "statement-add": (
                "compute a draft royalty statement for a month",
                _mut(
                    royalties.add_statement,
                    "code",
                    "agreement",
                    "period_start",
                    "period_end",
                    "money:gross",
                    "money:tax",
                    "money:refunds",
                    "money:discounts",
                    "source_ref",
                ),
                _args(
                    "--code --agreement --period-start --period-end --gross "
                    "--tax --refunds --discounts --source-ref"
                ),
            ),
            "statement-show": (
                "one royalty statement",
                _read(royalties.get_statement, "code"),
                _args("code"),
            ),
            "statement-list": (
                "royalty statements by status/agreement",
                _read(royalties.list_statements, "status", "agreement", "limit"),
                _args("--status? --agreement? --limit"),
            ),
            "statement-issue": (
                "issue a statement (posts marketing contribution)",
                _mut(royalties.issue_statement, "code", "issued_on", "due_on"),
                _args("code --issued-on --due-on"),
            ),
            "statement-void": (
                "void an unpaid statement (reverses contribution)",
                _mut(royalties.void_statement, "code", "on", "reason"),
                _args("code --on --reason"),
            ),
            "payment-add": (
                "pay a statement or shared-service allocation",
                _mut(
                    payments.record_payment,
                    "code",
                    "target_kind",
                    "target",
                    "money:amount",
                    "paid_on",
                    "method",
                    "reference",
                ),
                _args("--code --target-kind --target --amount --paid-on --method --reference"),
            ),
            "payment-list": (
                "franchise payments by target",
                _read(payments.list_payments, "target_kind", "target", "limit"),
                _args("--target-kind? --target? --limit"),
            ),
            "arrears": (
                "past-due statements and allocations (exit 1 if any)",
                _arrears,
                _args("--as-of"),
            ),
            "marketing-balance": (
                "marketing fund report as of a date",
                _read(fund.marketing_fund_report, "as_of"),
                _args("--as-of"),
            ),
            "marketing-spend": (
                "spend from the marketing fund",
                _mut(
                    fund.spend_marketing_fund,
                    "code",
                    "money:amount",
                    "occurred_on",
                    "description",
                ),
                _args("--code --amount --occurred-on --description"),
            ),
            "marketing-adjust": (
                "signed marketing fund correction",
                _mut(
                    fund.adjust_marketing_fund,
                    "code",
                    "money:amount",
                    "occurred_on",
                    "description",
                ),
                _args("--code --amount --occurred-on --description"),
            ),
        },
    )


def register(groups: SubParsers) -> None:
    group = c.add_group(
        groups,
        "franchise",
        "franchisees, agreements, territory grants, royalties, "
        "shared services, audits, transfers, openings",
    )
    _register_parties(group)
    _register_grants(group)
    _register_money(group)
    franchise_ops.register_ops(group)
