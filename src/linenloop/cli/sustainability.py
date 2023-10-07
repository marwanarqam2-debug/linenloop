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


def _factor_set(db: Database, a: Args) -> Result:
    return sustainability.set_emission_factor(
        db, c.actor_from(a), a.kind, a.grams, a.effective_from, a.source
    ), 0


def _factors(db: Database, a: Args) -> Result:
    return sustainability.list_emission_factors(db), 0


def _intensity(db: Database, a: Args) -> Result:
    return sustainability.intensity(db, a.period_start, a.period_end, a.plant), 0


def _target_set(db: Database, a: Args) -> Result:
    return sustainability.set_target(
        db, c.actor_from(a), a.code, a.metric, a.target_milli, a.period_start, a.period_end, a.plant
    ), 0


def _targets(db: Database, a: Args) -> Result:
    return sustainability.list_targets(db), 0


def _target_progress(db: Database, a: Args) -> Result:
    result = sustainability.target_progress(db, a.code)
    return result, 0 if result["met"] else 1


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


def _disposals(db: Database, a: Args) -> Result:
    return end_of_life.list_disposals(db, a.route, a.item, a.limit), 0


def _disposal_summary(db: Database, a: Args) -> Result:
    return end_of_life.disposal_summary(db, a.period_start, a.period_end), 0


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


def _wearer_add(db: Database, a: Args) -> Result:
    return uniforms.add_wearer(
        db, c.actor_from(a), a.code, a.customer, a.name, a.site, a.department
    ), 0


def _wearer_show(db: Database, a: Args) -> Result:
    return uniforms.get_wearer(db, a.code), 0


def _wearers_list(db: Database, a: Args) -> Result:
    return uniforms.list_wearers(db, a.customer, a.status, a.limit), 0


def _wearer_left(db: Database, a: Args) -> Result:
    return uniforms.set_wearer_status(db, c.actor_from(a), a.code, "left"), 0


def _fitting_set(db: Database, a: Args) -> Result:
    return uniforms.set_fitting(
        db, c.actor_from(a), a.code, a.item, a.size, a.sets, a.measured_on, a.notes
    ), 0


def _exchange(db: Database, a: Args) -> Result:
    return uniforms.exchange_size(
        db,
        c.actor_from(a),
        a.code,
        a.wearer,
        a.item,
        a.to_size,
        a.exchanged_on,
        a.quantity,
        a.reason,
    ), 0


def _exchange_history(db: Database, a: Args) -> Result:
    return uniforms.exchange_history(db, a.code), 0


def _size_demand(db: Database, a: Args) -> Result:
    return uniforms.size_demand(db, a.customer), 0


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


def _room_add(db: Database, a: Args) -> Result:
    return room_par.add_room_type(
        db,
        c.actor_from(a),
        a.code,
        a.customer,
        a.name,
        a.rooms,
        a.site,
        a.occupancy_bps,
        a.par_sets_milli,
    ), 0


def _room_show(db: Database, a: Args) -> Result:
    return room_par.get_room_type(db, a.code), 0


def _rooms_list(db: Database, a: Args) -> Result:
    return room_par.list_room_types(db, a.customer), 0


def _room_line(db: Database, a: Args) -> Result:
    return room_par.set_room_line(db, c.actor_from(a), a.code, a.item, a.pieces_per_room_milli), 0


def _par_model(db: Database, a: Args) -> Result:
    result = room_par.par_model(db, a.customer)
    return result, 1 if result["under_par_items"] else 0


def _par_scenario(db: Database, a: Args) -> Result:
    return room_par.occupancy_scenario(db, a.customer, a.occupancy_bps), 0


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
