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
                c.spec(
                    "code! name! bank! tail! kind! currency! opening! overdraft!",
                    "minimum! opened-on!",
                ),
            ),
            "bank-list": (
                "bank accounts with positions as of a date",
                _bank_list,
                c.spec("as-of! status currency @limit"),
            ),
            "bank-show": (
                "one bank account with its position",
                _bank_show,
                c.spec("=code as-of!"),
            ),
            "bank-status": (
                "freeze, reactivate or close a bank account",
                _bank_status,
                c.spec("=code status! on!"),
            ),
            "bank-movement": (
                "record a cash movement (kind carries the sign)",
                _movement,
                c.spec("account! kind! amount! value-on! reference!"),
            ),
            "bank-movements": (
                "cash movements for one account",
                _movements,
                c.spec("account! kind @limit"),
            ),
            "cash-position": (
                "cash position by account and currency (exit 1 below minimum)",
                _position,
                c.spec("as-of!"),
            ),
            "liquidity": (
                "liquidity forecast from real USD cash (exit 1 below reserve)",
                _liquidity,
                c.spec("as-of! weeks:int! reserve! include-deposits:flag"),
            ),
            "transfer-create": (
                "create a pending internal transfer",
                _transfer_create,
                c.spec("code! from-account! to-account! amount! value-on! reference!"),
            ),
            "transfer-show": (
                "one transfer with its movements",
                _transfer_show,
                c.spec("=code"),
            ),
            "transfer-execute": (
                "execute a pending transfer (both movements, one transaction)",
                _transfer_execute,
                c.spec("=code on!"),
            ),
            "transfer-cancel": (
                "cancel a pending transfer",
                _transfer_cancel,
                c.spec("=code reason!"),
            ),
            "transfer-reverse": (
                "reverse an executed transfer with a mirror pair",
                _transfer_reverse,
                c.spec("=code on! reason!"),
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
                c.spec("code! name! minor-exponent:int! symbol"),
            ),
            "fx-rate-add": (
                "record an FX rate effective from a date (foreign per 1 USD)",
                _fx_rate_add,
                c.spec("currency! effective-on! rate! source!"),
            ),
            "fx-rate-on": (
                "the rate in force on a date",
                _fx_rate_on,
                c.spec("currency! on!"),
            ),
            "fx-convert": (
                "preview a USD amount in a currency at the rate in force",
                _fx_convert,
                c.spec("currency! amount! on!"),
            ),
            "invoice-fx-assign": (
                "derive an invoice's foreign-currency presentation amounts",
                _invoice_fx_assign,
                c.spec("invoice! currency! as-of!"),
            ),
            "invoice-fx-show": (
                "an invoice's prepared amounts (exit 1 when stale)",
                _invoice_fx_show,
                c.spec("invoice!"),
            ),
            "fx-stale": (
                "currencies whose rate in force is stale or missing",
                _fx_stale,
                c.spec("as-of! max-age-days:int!"),
            ),
            "fx-revalue": (
                "revalue open foreign balances at current rates",
                _fx_revalue,
                c.spec("as-of!"),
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
