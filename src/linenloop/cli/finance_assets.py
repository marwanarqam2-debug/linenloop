"""Fixed-asset, cash-flow and period command groups."""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import assets, cashflow, periods
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.money import parse_cents

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted
LIMIT, PERIOD = c.LIMIT_ARG, c.PERIOD_ARGS


def _asset_add(db: Database, a: Args) -> Result:
    return assets.register_asset(
        db,
        c.actor_from(a),
        a.code,
        a.name,
        a.kind,
        a.acquired_on,
        parse_cents(a.cost, "asset cost"),
        a.life_months,
        parse_cents(a.residual, "residual value") if a.residual else 0,
        a.method,
        a.machine,
        a.vehicle,
        a.plant,
        a.centre or "",
    ), 0


_asset_show = c.call_handler(assets.get_asset, "code")


_assets_list = c.call_handler(assets.list_assets, "kind", "status", "plant", "limit")


_asset_schedule = c.call_handler(assets.depreciation_schedule, "code")


_depreciate = c.call_handler(assets.run_depreciation, "period", actor=True)


_asset_dispose = c.call_handler(
    assets.dispose_asset,
    "code",
    "disposed_on",
    "proceeds",
    actor=True,
    money=(("proceeds", "proceeds"),),
)


_asset_summary = c.call_handler(assets.asset_register_summary, "as_of")


def _register_assets(groups: SubParsers) -> None:
    g = c.add_group(groups, "asset", "fixed-asset register and depreciation")
    c.register_table(
        g,
        {
            "add": (
                "register a fixed asset",
                _asset_add,
                (
                    req("--code"),
                    req("--name"),
                    req("--kind"),
                    req("--acquired-on"),
                    req("--cost"),
                    int_arg("--life-months"),
                    "--residual",
                    dft("--method", "straight_line"),
                    "--machine",
                    "--vehicle",
                    "--plant",
                    "--centre",
                ),
            ),
            "show": ("show one asset", _asset_show, ("code",)),
            "schedule": ("depreciation history of an asset", _asset_schedule, ("code",)),
            "depreciate": ("run monthly depreciation", _depreciate, (req("--period"),)),
            "dispose": (
                "dispose of an asset",
                _asset_dispose,
                ("code", req("--disposed-on"), req("--proceeds")),
            ),
            "summary": ("register summary by kind", _asset_summary, (req("--as-of"),)),
        },
    )
    c.list_leaf(g, "list fixed assets", _assets_list, "--kind", "--status", "--plant")


_cashflow_run = c.call_handler(
    cashflow.run_forecast,
    "code",
    "as_of",
    "weeks",
    "opening",
    "include_deposits",
    actor=True,
    money=(("opening", "opening balance"),),
    negative_key="negative_weeks",
)


_cashflow_show = c.call_handler(cashflow.get_forecast, "code")


_cashflow_list = c.call_handler(cashflow.list_forecasts, "limit")


_cashflow_compare = c.call_handler(cashflow.forecast_vs_actual, "code", "as_of")


def _register_cashflow(groups: SubParsers) -> None:
    g = c.add_group(groups, "cashflow", "cash-flow forecasting")
    c.register_table(
        g,
        {
            "run": (
                "run and store a forecast (exit 1 if a week goes negative)",
                _cashflow_run,
                (
                    req("--code"),
                    req("--as-of"),
                    int_arg("--weeks", 13),
                    dft("--opening", "0"),
                    c.flag("--include-deposits"),
                ),
            ),
            "show": ("show a stored forecast", _cashflow_show, ("code",)),
            "compare": (
                "forecast versus actual cash moved",
                _cashflow_compare,
                ("code", req("--as-of")),
            ),
        },
    )
    c.list_leaf(g, "list forecasts", _cashflow_list)


_period_add = c.call_handler(periods.create_period, "code", actor=True)


_periods_list = c.call_handler(periods.list_periods, "status")


def _period_checklist(db: Database, a: Args) -> Result:
    rows = periods.checklist(db, a.code)
    outstanding = [row for row in rows if row["required"] and not row["done_at"]]
    return rows, 1 if outstanding else 0


_period_item_add = c.call_handler(
    periods.add_checklist_item, "code", "item", "label", "required", actor=True
)


_period_item_done = c.call_handler(
    periods.complete_checklist_item, "code", "item", "note", actor=True
)


_period_reopen = c.call_handler(periods.reopen_period, "code", "reason", actor=True)


def _register_periods(groups: SubParsers) -> None:
    g = c.add_group(groups, "period", "accounting periods and month-end close")
    c.register_table(
        g,
        {
            "add": ("create a period (YYYY-MM)", _period_add, (req("--code"),)),
            "checklist": (
                "close checklist (exit 1 while required items outstanding)",
                _period_checklist,
                ("code",),
            ),
            "item-add": (
                "add a checklist item",
                _period_item_add,
                ("code", req("--item"), req("--label"), c.flag("--required")),
            ),
            "item-done": (
                "sign off a checklist item",
                _period_item_done,
                ("code", req("--item"), dft("--note", "")),
            ),
            "reopen": ("reopen a closed period", _period_reopen, ("code", req("--reason"))),
        },
    )
    c.list_leaf(g, "list periods", _periods_list, "--status")
    c.code_leaf(g, "close", "close a period (second person)", periods.close_period)
    c.code_leaf(g, "lock", "lock a closed period", periods.lock_period)


def register(groups: SubParsers) -> None:
    _register_assets(groups)
    _register_cashflow(groups)
    _register_periods(groups)
