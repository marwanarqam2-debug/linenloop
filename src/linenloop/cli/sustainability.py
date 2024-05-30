"""Sustainability command groups: sustain, textile, wearer, room."""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import end_of_life, room_par, sustainability, uniforms
from linenloop.cli import common as c
from linenloop.cli import textile as textile_cli
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted
LIMIT, PERIOD = c.LIMIT_ARG, c.PERIOD_ARGS


_factor_set = c.call_handler(
    sustainability.set_emission_factor, "kind", "grams", "effective_from", "source", actor=True
)


_factors = c.call_handler(sustainability.list_emission_factors)


_intensity = c.call_handler(sustainability.intensity, "period_start", "period_end", "plant")


_target_set = c.call_handler(
    sustainability.set_target,
    "code",
    "metric",
    "target_milli",
    "period_start",
    "period_end",
    "plant",
    actor=True,
)


_targets = c.call_handler(sustainability.list_targets)


_target_progress = c.call_handler(sustainability.target_progress, "code", negative_unless_key="met")


def _register_sustain(groups: SubParsers) -> None:
    g = c.add_group(groups, "sustain", "utility intensity, carbon and targets")
    c.register_table(
        g,
        {
            "factor-set": (
                "set an emission factor (grams CO2e per unit)",
                _factor_set,
                (req("--kind"), int_arg("--grams"), req("--effective-from"), req("--source")),
            ),
            "factors": ("list emission factors", _factors, ()),
            "intensity": (
                "water/energy/carbon per kg by plant and programme",
                _intensity,
                (*PERIOD, "--plant"),
            ),
            "target-set": (
                "set an intensity target",
                _target_set,
                (req("--code"), req("--metric"), int_arg("--target-milli"), *PERIOD, "--plant"),
            ),
            "targets": ("list intensity targets", _targets, ()),
            "target-progress": (
                "actual versus target (exit 1 when missed)",
                _target_progress,
                ("code",),
            ),
        },
    )


def _dispose(db: Database, a: Args) -> Result:
    return end_of_life.record_disposal(
        db,
        c.actor_from(a),
        a.code,
        a.item,
        a.quantity,
        a.route,
        a.disposed_on,
        a.reason,
        a.destination,
        a.piece_tag or "",
    ), 0


_disposals = c.call_handler(end_of_life.list_disposals, "route", "item", "limit")


_disposal_summary = c.call_handler(end_of_life.disposal_summary, "period_start", "period_end")


def _mass_balance(db: Database, a: Args) -> Result:
    rows = end_of_life.mass_balance(db, a.item)
    return rows, 1 if any(row["variance_pieces"] for row in rows) else 0


def _register_textile(groups: SubParsers) -> None:
    g = c.add_group(groups, "textile", "fabric science, end-of-life and mass balance")
    c.register_table(
        g,
        {
            "dispose": (
                "record an end-of-life disposal",
                _dispose,
                (
                    req("--code"),
                    req("--item"),
                    int_arg("--quantity", 1),
                    req("--route"),
                    req("--disposed-on"),
                    dft("--reason", ""),
                    dft("--destination", ""),
                    "--piece-tag",
                ),
            ),
            "summary": ("disposals by route with diversion rate", _disposal_summary, PERIOD),
            "mass-balance": (
                "in versus out plus remaining (exit 1 on variance)",
                _mass_balance,
                ("--item",),
            ),
        },
    )
    c.list_leaf(g, "list disposals", _disposals, "--route", "--item")
    textile_cli.register_leaves(g)


_wearer_add = c.call_handler(
    uniforms.add_wearer, "code", "customer", "name", "site", "department", actor=True
)


_wearer_show = c.call_handler(uniforms.get_wearer, "code")


_wearers_list = c.call_handler(uniforms.list_wearers, "customer", "status", "limit")


def _wearer_left(db: Database, a: Args) -> Result:
    return uniforms.set_wearer_status(db, c.actor_from(a), a.code, "left"), 0


_fitting_set = c.call_handler(
    uniforms.set_fitting, "code", "item", "size", "sets", "measured_on", "notes", actor=True
)


_exchange = c.call_handler(
    uniforms.exchange_size,
    "code",
    "wearer",
    "item",
    "to_size",
    "exchanged_on",
    "quantity",
    "reason",
    actor=True,
)


_exchange_history = c.call_handler(uniforms.exchange_history, "code")


_size_demand = c.call_handler(uniforms.size_demand, "customer")


def _register_wearers(groups: SubParsers) -> None:
    g = c.add_group(groups, "wearer", "uniform wearers and fitting profiles")
    c.register_table(
        g,
        {
            "add": (
                "add a wearer",
                _wearer_add,
                (
                    req("--code"),
                    req("--customer"),
                    req("--name"),
                    "--site",
                    dft("--department", ""),
                ),
            ),
            "show": ("show a wearer with fitting profile", _wearer_show, ("code",)),
            "left": ("mark a wearer as left", _wearer_left, ("code",)),
            "fitting": (
                "set a fitting profile entry",
                _fitting_set,
                (
                    "code",
                    req("--item"),
                    req("--size"),
                    int_arg("--sets", 1),
                    "--measured-on",
                    dft("--notes", ""),
                ),
            ),
            "exchange": (
                "exchange a size",
                _exchange,
                (
                    req("--code"),
                    req("--wearer"),
                    req("--item"),
                    req("--to-size"),
                    req("--exchanged-on"),
                    int_arg("--quantity", 1),
                    dft("--reason", ""),
                ),
            ),
            "exchanges": ("size exchange history", _exchange_history, ("code",)),
            "size-demand": ("sets required by item and size", _size_demand, ("--customer",)),
        },
    )
    c.list_leaf(g, "list wearers", _wearers_list, "--customer", "--status")


_room_add = c.call_handler(
    room_par.add_room_type,
    "code",
    "customer",
    "name",
    "rooms",
    "site",
    "occupancy_bps",
    "par_sets_milli",
    actor=True,
)


_room_show = c.call_handler(room_par.get_room_type, "code")


_rooms_list = c.call_handler(room_par.list_room_types, "customer")


_room_line = c.call_handler(
    room_par.set_room_line, "code", "item", "pieces_per_room_milli", actor=True
)


_par_model = c.call_handler(room_par.par_model, "customer", negative_key="under_par_items")


_par_scenario = c.call_handler(room_par.occupancy_scenario, "customer", "occupancy_bps")


def _register_rooms(groups: SubParsers) -> None:
    g = c.add_group(groups, "room", "hotel room-type par modelling")
    c.register_table(
        g,
        {
            "add": (
                "add a room type",
                _room_add,
                (
                    req("--code"),
                    req("--customer"),
                    req("--name"),
                    int_arg("--rooms"),
                    "--site",
                    int_arg("--occupancy-bps", 10000),
                    int_arg("--par-sets-milli", 3000),
                ),
            ),
            "show": ("show a room type with its lines", _room_show, ("code",)),
            "line": (
                "set pieces per room for an item",
                _room_line,
                ("code", req("--item"), int_arg("--pieces-per-room-milli")),
            ),
            "par-model": (
                "required versus contract par (exit 1 when under par)",
                _par_model,
                (req("--customer"),),
            ),
            "scenario": (
                "required par at a given occupancy",
                _par_scenario,
                (req("--customer"), int_arg("--occupancy-bps")),
            ),
        },
    )
    c.list_leaf(g, "list room types", _rooms_list, "--customer")
    c.code_leaf(g, "retire", "retire a room type", room_par.retire_room_type)


def register(groups: SubParsers) -> None:
    _register_sustain(groups)
    _register_textile(groups)
    _register_wearers(groups)
    _register_rooms(groups)
