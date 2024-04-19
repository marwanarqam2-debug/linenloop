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

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted
LIMIT = c.LIMIT_ARG


_bank_add = c.call_handler(
    treasury.add_bank_account,
    "code",
    "name",
    "bank",
    "tail",
    "kind",
    "currency",
    "opening",
    "overdraft",
    "minimum",
    "opened_on",
    actor=True,
    money=(
        ("opening", "opening balance"),
        ("overdraft", "overdraft limit"),
        ("minimum", "minimum balance"),
    ),
)


_bank_list = c.call_handler(treasury.list_bank_accounts, "as_of", "status", "currency", "limit")


_bank_show = c.call_handler(treasury.get_bank_account, "code", "as_of")


_bank_status = c.call_handler(treasury.set_bank_account_status, "code", "status", "on", actor=True)


_movement = c.call_handler(
    treasury.record_movement,
    "account",
    "kind",
    "amount",
    "value_on",
    "reference",
    actor=True,
    money=(("amount", "movement amount"),),
)


_movements = c.call_handler(treasury.list_movements, "account", "limit", "kind")


_position = c.call_handler(treasury.cash_position, "as_of", negative_key="below_minimum")


_liquidity = c.call_handler(
    treasury_liquidity.liquidity_forecast,
    "as_of",
    "weeks",
    "reserve",
    "include_deposits",
    money=(("reserve", "reserve"),),
    negative_key="weeks_below_reserve",
)


_transfer_create = c.call_handler(
    treasury_transfers.create_transfer,
    "code",
    "from_account",
    "to_account",
    "amount",
    "value_on",
    "reference",
    actor=True,
    money=(("amount", "transfer amount"),),
)


_transfer_show = c.call_handler(treasury_transfers.get_transfer, "code")


_transfer_execute = c.call_handler(treasury_transfers.execute_transfer, "code", "on", actor=True)


_transfer_cancel = c.call_handler(treasury_transfers.cancel_transfer, "code", "reason", actor=True)


_transfer_reverse = c.call_handler(
    treasury_transfers.reverse_transfer, "code", "on", "reason", actor=True
)


def _currency_add(db: Database, a: Args) -> Result:
    return currencies.add_currency(
        db, c.actor_from(a), a.code, a.name, a.minor_exponent, a.symbol or ""
    ), 0


_fx_rate_add = c.call_handler(
    currencies.add_fx_rate, "currency", "effective_on", "rate", "source", actor=True
)


_fx_rate_on = c.call_handler(currencies.rate_on, "currency", "on")


_fx_convert = c.call_handler(
    currencies.convert, "currency", "amount", "on", money=(("amount", "usd amount"),)
)


_invoice_fx_assign = c.call_handler(
    invoice_fx.assign_invoice_currency, "invoice", "currency", "as_of", actor=True
)


_invoice_fx_show = c.call_handler(invoice_fx.get_invoice_fx, "invoice", negative_key="stale")


_fx_revalue = c.call_handler(invoice_fx.revaluation_report, "as_of", negative_key="stale_invoices")


_fx_stale = c.call_handler(
    finance2_reports.stale_fx_rates, "as_of", "max_age_days", negative_key="stale_currencies"
)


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
