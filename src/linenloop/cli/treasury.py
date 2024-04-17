"""Treasury command group: bank accounts, transfers, currencies, FX.

Money arguments are decimal strings parsed exactly to cents; dates
are explicit wherever a figure depends on them, because a balance
"as of whenever this ran" cannot be reproduced or audited. Exit 1
is the negative answer: a cash position with accounts below their
minimum, a liquidity forecast closing below the stated reserve, a
revaluation with stale snapshots.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    currencies,
    finance2_reports,
    invoice_fx,
    treasury,
    treasury_liquidity,
    treasury_transfers,
)
from linenloop.cli import common as c
from linenloop.cli import treasury_ops
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.money import parse_cents

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted
LIMIT = c.LIMIT_ARG


def _bank_add(db: Database, a: Args) -> Result:
    return treasury.add_bank_account(
        db,
        c.actor_from(a),
        a.code,
        a.name,
        a.bank,
        a.tail,
        a.kind,
        a.currency,
        parse_cents(a.opening, "opening balance"),
        parse_cents(a.overdraft, "overdraft limit"),
        parse_cents(a.minimum, "minimum balance"),
        a.opened_on,
    ), 0


def _bank_list(db: Database, a: Args) -> Result:
    return treasury.list_bank_accounts(db, a.as_of, a.status, a.currency, a.limit), 0


def _bank_show(db: Database, a: Args) -> Result:
    return treasury.get_bank_account(db, a.code, a.as_of), 0


def _bank_status(db: Database, a: Args) -> Result:
    return treasury.set_bank_account_status(db, c.actor_from(a), a.code, a.status, a.on), 0


def _movement(db: Database, a: Args) -> Result:
    return treasury.record_movement(
        db,
        c.actor_from(a),
        a.account,
        a.kind,
        parse_cents(a.amount, "movement amount"),
        a.value_on,
        a.reference,
    ), 0


def _movements(db: Database, a: Args) -> Result:
    return treasury.list_movements(db, a.account, a.limit, a.kind), 0


def _position(db: Database, a: Args) -> Result:
    result = treasury.cash_position(db, a.as_of)
    return result, 1 if result["below_minimum"] else 0


def _liquidity(db: Database, a: Args) -> Result:
    result = treasury_liquidity.liquidity_forecast(
        db,
        a.as_of,
        a.weeks,
        parse_cents(a.reserve, "reserve"),
        a.include_deposits,
    )
    return result, 1 if result["weeks_below_reserve"] else 0


def _transfer_create(db: Database, a: Args) -> Result:
    return treasury_transfers.create_transfer(
        db,
        c.actor_from(a),
        a.code,
        a.from_account,
        a.to_account,
        parse_cents(a.amount, "transfer amount"),
        a.value_on,
        a.reference,
    ), 0


def _transfer_show(db: Database, a: Args) -> Result:
    return treasury_transfers.get_transfer(db, a.code), 0


def _transfer_execute(db: Database, a: Args) -> Result:
    return treasury_transfers.execute_transfer(db, c.actor_from(a), a.code, a.on), 0


def _transfer_cancel(db: Database, a: Args) -> Result:
    return treasury_transfers.cancel_transfer(db, c.actor_from(a), a.code, a.reason), 0


def _transfer_reverse(db: Database, a: Args) -> Result:
    return treasury_transfers.reverse_transfer(db, c.actor_from(a), a.code, a.on, a.reason), 0


def _currency_add(db: Database, a: Args) -> Result:
    return currencies.add_currency(
        db, c.actor_from(a), a.code, a.name, a.minor_exponent, a.symbol or ""
    ), 0


def _fx_rate_add(db: Database, a: Args) -> Result:
    return currencies.add_fx_rate(
        db, c.actor_from(a), a.currency, a.effective_on, a.rate, a.source
    ), 0


def _fx_rate_on(db: Database, a: Args) -> Result:
    return currencies.rate_on(db, a.currency, a.on), 0


def _fx_convert(db: Database, a: Args) -> Result:
    return currencies.convert(db, a.currency, parse_cents(a.amount, "usd amount"), a.on), 0


def _invoice_fx_assign(db: Database, a: Args) -> Result:
    return invoice_fx.assign_invoice_currency(
        db, c.actor_from(a), a.invoice, a.currency, a.as_of
    ), 0


def _invoice_fx_show(db: Database, a: Args) -> Result:
    result = invoice_fx.get_invoice_fx(db, a.invoice)
    return result, 1 if result["stale"] else 0


def _fx_revalue(db: Database, a: Args) -> Result:
    result = invoice_fx.revaluation_report(db, a.as_of)
    return result, 1 if result["stale_invoices"] else 0


def _fx_stale(db: Database, a: Args) -> Result:
    result = finance2_reports.stale_fx_rates(db, a.as_of, a.max_age_days)
    return result, 1 if result["stale_currencies"] else 0


def _register_bank(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "bank-add": (
                "open a bank account record (tail only, never the full number)",
                _bank_add,
                (
                    req("--code"),
                    req("--name"),
                    req("--bank"),
                    req("--tail"),
                    req("--kind"),
                    req("--currency"),
                    req("--opening"),
                    req("--overdraft"),
                    req("--minimum"),
                    req("--opened-on"),
                ),
            ),
            "bank-list": (
                "bank accounts with positions as of a date",
                _bank_list,
                (req("--as-of"), "--status", "--currency", LIMIT),
            ),
            "bank-show": (
                "one bank account with its position",
                _bank_show,
                ("code", req("--as-of")),
            ),
            "bank-status": (
                "freeze, reactivate or close a bank account",
                _bank_status,
                ("code", req("--status"), req("--on")),
            ),
            "bank-movement": (
                "record a cash movement (kind carries the sign)",
                _movement,
                (
                    req("--account"),
                    req("--kind"),
                    req("--amount"),
                    req("--value-on"),
                    req("--reference"),
                ),
            ),
            "bank-movements": (
                "cash movements for one account",
                _movements,
                (req("--account"), "--kind", LIMIT),
            ),
            "cash-position": (
                "cash position by account and currency (exit 1 below minimum)",
                _position,
                (req("--as-of"),),
            ),
            "liquidity": (
                "liquidity forecast from real USD cash (exit 1 below reserve)",
                _liquidity,
                (
                    req("--as-of"),
                    int_arg("--weeks"),
                    req("--reserve"),
                    c.flag("--include-deposits"),
                ),
            ),
            "transfer-create": (
                "create a pending internal transfer",
                _transfer_create,
                (
                    req("--code"),
                    req("--from-account"),
                    req("--to-account"),
                    req("--amount"),
                    req("--value-on"),
                    req("--reference"),
                ),
            ),
            "transfer-show": (
                "one transfer with its movements",
                _transfer_show,
                ("code",),
            ),
            "transfer-execute": (
                "execute a pending transfer (both movements, one transaction)",
                _transfer_execute,
                ("code", req("--on")),
            ),
            "transfer-cancel": (
                "cancel a pending transfer",
                _transfer_cancel,
                ("code", req("--reason")),
            ),
            "transfer-reverse": (
                "reverse an executed transfer with a mirror pair",
                _transfer_reverse,
                ("code", req("--on"), req("--reason")),
            ),
        },
    )


def _register_fx(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "currency-add": (
                "register a currency with its minor-unit exponent",
                _currency_add,
                (req("--code"), req("--name"), int_arg("--minor-exponent"), "--symbol"),
            ),
            "fx-rate-add": (
                "record an FX rate effective from a date (foreign per 1 USD)",
                _fx_rate_add,
                (
                    req("--currency"),
                    req("--effective-on"),
                    req("--rate"),
                    req("--source"),
                ),
            ),
            "fx-rate-on": (
                "the rate in force on a date",
                _fx_rate_on,
                (req("--currency"), req("--on")),
            ),
            "fx-convert": (
                "preview a USD amount in a currency at the rate in force",
                _fx_convert,
                (req("--currency"), req("--amount"), req("--on")),
            ),
            "invoice-fx-assign": (
                "derive an invoice's foreign-currency presentation amounts",
                _invoice_fx_assign,
                (req("--invoice"), req("--currency"), req("--as-of")),
            ),
            "invoice-fx-show": (
                "an invoice's prepared amounts (exit 1 when stale)",
                _invoice_fx_show,
                (req("--invoice"),),
            ),
            "fx-stale": (
                "currencies whose rate in force is stale or missing",
                _fx_stale,
                (req("--as-of"), int_arg("--max-age-days")),
            ),
            "fx-revalue": (
                "revalue open foreign balances at current rates",
                _fx_revalue,
                (req("--as-of"),),
            ),
        },
    )
    c.code_leaf(group, "currency-retire", "retire a currency", currencies.retire_currency)


def register(groups: SubParsers) -> None:
    group = c.add_group(
        groups,
        "treasury",
        "bank accounts, transfers, FX preparation, settlements, dunning, revenue",
    )
    _register_bank(group)
    _register_fx(group)
    treasury_ops.register_ops(group)
