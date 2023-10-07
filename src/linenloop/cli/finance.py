"""Finance command groups: gl, budget, asset, cashflow, period."""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import budgets, gl, journal_sources
from linenloop.cli import common as c
from linenloop.cli import finance_assets
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.errors import ValidationError
from linenloop.money import parse_cents

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted
LIMIT, PERIOD = c.LIMIT_ARG, c.PERIOD_ARGS


def _parse_lines(text: str) -> list[gl.Line]:
    lines: list[gl.Line] = []
    for part in text.split(","):
        fields = part.strip().split(":")
        if len(fields) not in (3, 4) or fields[1] not in ("debit", "credit"):
            raise ValidationError(
                "journal lines must be ACCOUNT:debit|credit:AMOUNT[:CENTRE],"
                f" comma-separated: {part!r}"
            )
        amount = parse_cents(fields[2], "journal amount")
        centre = fields[3] if len(fields) == 4 else ""
        lines.append(
            (
                fields[0],
                amount if fields[1] == "debit" else 0,
                amount if fields[1] == "credit" else 0,
                centre,
                "",
            )
        )
    return lines


# --- gl handlers ------------------------------------------------------------


def _account_add(db: Database, a: Args) -> Result:
    return gl.add_account(db, c.actor_from(a), a.code, a.name, a.kind, a.normal_balance), 0


def _accounts(db: Database, a: Args) -> Result:
    return gl.list_accounts(db, a.kind, a.status, a.limit), 0


def _mapping_set(db: Database, a: Args) -> Result:
    return gl.set_mapping(db, c.actor_from(a), a.role, a.account), 0


def _mappings(db: Database, a: Args) -> Result:
    return gl.list_mappings(db), 0


def _centre_add(db: Database, a: Args) -> Result:
    return gl.add_cost_centre(db, c.actor_from(a), a.code, a.name, a.plant), 0


def _centres(db: Database, a: Args) -> Result:
    return gl.list_cost_centres(db, a.plant), 0


def _entry_add(db: Database, a: Args) -> Result:
    return gl.create_entry(db, c.actor_from(a), a.code, a.date, _parse_lines(a.lines), a.memo), 0


def _entry_show(db: Database, a: Args) -> Result:
    return gl.get_entry(db, a.code), 0


def _entries(db: Database, a: Args) -> Result:
    return gl.list_entries(db, a.status, a.source_kind, a.limit), 0


def _entry_reverse(db: Database, a: Args) -> Result:
    return gl.reverse_entry(db, c.actor_from(a), a.code, a.reversal_code, a.date, a.reason), 0


def _generate(db: Database, a: Args) -> Result:
    return journal_sources.generate_journals(db, c.actor_from(a), a.period_start, a.period_end), 0


def _post_drafts(db: Database, a: Args) -> Result:
    result = journal_sources.post_drafts(db, c.actor_from(a), a.period_start, a.period_end)
    return result, 1 if result["refused"] else 0


def _trial_balance(db: Database, a: Args) -> Result:
    return gl.trial_balance(db, a.as_of), 0


def _ledger(db: Database, a: Args) -> Result:
    return gl.account_ledger(db, a.account, a.period_start, a.period_end), 0


def _export(db: Database, a: Args) -> Result:
    if a.format == "csv":
        return {"content": gl.export_journal_csv(db, a.period_start, a.period_end)}, 0
    return gl.export_journal(db, a.period_start, a.period_end), 0


def _register_gl(groups: SubParsers) -> None:
    g = c.add_group(groups, "gl", "general ledger accounts and journals")
    c.register_table(
        g,
        {
            "account-add": (
                "add a GL account",
                _account_add,
                (req("--code"), req("--name"), req("--kind"), "--normal-balance"),
            ),
            "accounts": ("list GL accounts", _accounts, ("--kind", "--status", LIMIT)),
            "mapping-set": (
                "map a role to an account",
                _mapping_set,
                (req("--role"), req("--account")),
            ),
            "mappings": ("role to account mappings", _mappings, ()),
            "centre-add": (
                "add a cost centre",
                _centre_add,
                (req("--code"), req("--name"), "--plant"),
            ),
            "centres": ("list cost centres", _centres, ("--plant",)),
            "entry-add": (
                "add a manual journal entry",
                _entry_add,
                (req("--code"), req("--date"), req("--lines"), dft("--memo", "")),
            ),
            "entry-show": ("show one journal entry", _entry_show, ("code",)),
            "entries": ("list journal entries", _entries, ("--status", "--source-kind", LIMIT)),
            "entry-reverse": (
                "reverse a posted entry",
                _entry_reverse,
                ("code", req("--reversal-code"), req("--date"), req("--reason")),
            ),
            "generate": ("journal operational events in a period", _generate, PERIOD),
            "post-drafts": ("post draft entries in a period", _post_drafts, PERIOD),
            "trial-balance": ("posted totals per account", _trial_balance, (req("--as-of"),)),
            "ledger": ("one account's posted lines", _ledger, (req("--account"), *PERIOD)),
            "export": (
                "journal export for the external ledger",
                _export,
                (*PERIOD, dft("--format", "json")),
            ),
        },
    )
    c.code_leaf(g, "account-retire", "retire a GL account", gl.retire_account)
    c.code_leaf(g, "entry-post", "post a draft entry", gl.post_entry)
    c.code_leaf(g, "entry-delete", "delete a draft entry", gl.delete_draft)


# --- budget handlers --------------------------------------------------------


def _budget_add(db: Database, a: Args) -> Result:
    return budgets.create_budget(
        db, c.actor_from(a), a.code, a.name, a.period_start, a.period_end
    ), 0


def _budget_line(db: Database, a: Args) -> Result:
    return budgets.set_budget_line(
        db, c.actor_from(a), a.code, a.centre, a.category, parse_cents(a.amount, "budget amount")
    ), 0


def _budget_show(db: Database, a: Args) -> Result:
    return budgets.get_budget(db, a.code), 0


def _budgets_list(db: Database, a: Args) -> Result:
    return budgets.list_budgets(db, a.status, a.limit), 0


def _budget_vs_actual(db: Database, a: Args) -> Result:
    return budgets.budget_vs_actual(db, a.code), 0


def _budget_by_plant(db: Database, a: Args) -> Result:
    return budgets.budget_by_plant(db, a.code), 0


def _budget_copy(db: Database, a: Args) -> Result:
    return budgets.copy_budget(
        db, c.actor_from(a), a.code, a.new_code, a.period_start, a.period_end
    ), 0


def _register_budgets(groups: SubParsers) -> None:
    g = c.add_group(groups, "budget", "budgets versus actuals")
    c.register_table(
        g,
        {
            "add": ("create a budget", _budget_add, (req("--code"), req("--name"), *PERIOD)),
            "line": (
                "set a budget line",
                _budget_line,
                ("code", req("--centre"), req("--category"), req("--amount")),
            ),
            "show": ("show a budget with its lines", _budget_show, ("code",)),
            "vs-actual": ("budget versus posted actuals", _budget_vs_actual, ("code",)),
            "by-plant": ("budget versus actual by plant", _budget_by_plant, ("code",)),
            "copy": (
                "copy a budget to a new period",
                _budget_copy,
                ("code", req("--new-code"), *PERIOD),
            ),
        },
    )
    c.list_leaf(g, "list budgets", _budgets_list, "--status")
    c.code_leaf(g, "approve", "approve and freeze a budget", budgets.approve_budget)
    c.code_leaf(g, "archive", "archive a budget", budgets.archive_budget)


# --- asset handlers ---------------------------------------------------------


# --- cashflow handlers ------------------------------------------------------


# --- period handlers --------------------------------------------------------


def register(groups: SubParsers) -> None:
    finance_assets.register(groups)
    _register_gl(groups)
    _register_budgets(groups)
