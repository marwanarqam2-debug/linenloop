"""Campus command group: institutions, halls, waves, teams.

Money is entered as decimal amounts and stored as integer cents;
ratios are basis points. Dates decisions depend on are explicit
flags; nothing reads the clock. Exit 1 is the negative answer: a
fixture return that raises a kit charge, a peak plan that is not
ready, an overview that is not ready. Fixtures in play, fittings,
credit, lost property, charge runs, peak plans, reports and the
overview live in :mod:`linenloop.cli.campus_ops`, sharing this
group. Wave confirmation is a second-person act, so the actor flag
matters on that leaf.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    campus_fixtures,
    campus_halls,
    campus_institutions,
    campus_teams,
    campus_waves,
)
from linenloop.cli import common as c
from linenloop.cli.campus_ops import register_ops

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
ins, hl, wv = campus_institutions, campus_halls, campus_waves
tm, fx = campus_teams, campus_fixtures


def register(groups: SubParsers) -> None:
    group = c.add_group(groups, "campus", "universities, halls, sports kits and student credit")
    c.register_table(
        group,
        {
            "inst-add": (
                "register an institution with its changeover crew",
                call(
                    ins.add_institution,
                    "code",
                    "name",
                    "kind",
                    "crew_beds_per_day",
                    actor=True,
                    kw={"city": "city"},
                ),
                c.spec("code! name! kind! crew-beds-per-day:int! city:default="),
            ),
            "inst-list": (
                "institutions by kind",
                call(ins.list_institutions, "kind", "limit"),
                c.spec("kind @limit"),
            ),
            "inst-show": (
                "one institution with terms and estate counts",
                call(ins.institution_detail, "code"),
                c.spec("=code"),
            ),
            "term-add": (
                "add a term calendar bounding arrival and departure",
                call(
                    ins.add_term,
                    "code",
                    "institution",
                    "label",
                    "starts_on",
                    "ends_on",
                    "arrival_on",
                    "departure_on",
                    actor=True,
                ),
                c.spec(
                    "code! institution! label! starts-on! ends-on!",
                    "arrival-on! departure-on!",
                ),
            ),
            "hall-add": (
                "open a hall with its bed-linen programme",
                call(
                    hl.add_hall,
                    "code",
                    "institution",
                    "name",
                    "bed_capacity",
                    "occupied_beds",
                    "spare_bps",
                    "changes_per_week",
                    actor=True,
                ),
                c.spec(
                    "code! institution! name! bed-capacity:int!",
                    "occupied-beds:int=0 spare-bps:int=1000 changes-per-week:int=1",
                ),
            ),
            "hall-show": (
                "one hall with par, waves and held lost property",
                call(hl.hall_detail, "code"),
                c.spec("=code"),
            ),
            "hall-occupancy": (
                "record occupied beds; par follows occupancy",
                call(hl.set_occupancy, "code", "occupied_beds", actor=True),
                c.spec("=code occupied-beds:int!"),
            ),
            "hall-programme": (
                "restate spare ratio and change frequency; par follows",
                call(hl.set_programme, "code", "spare_bps", "changes_per_week", actor=True),
                c.spec("=code spare-bps:int! changes-per-week:int!"),
            ),
            "hall-status": (
                "refurbish, close or reopen a hall, empty before it shuts",
                call(hl.set_hall_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "wave-add": (
                "plan a changeover wave under shared crew capacity",
                call(
                    wv.add_wave,
                    "code",
                    "term",
                    "hall",
                    "kind",
                    "starts_on",
                    "ends_on",
                    "beds",
                    actor=True,
                ),
                c.spec("code! term! hall! kind! starts-on! ends-on! beds:int!"),
            ),
            "wave-list": (
                "changeover waves by term, hall and status",
                call(wv.list_waves, "term", "hall", "status", "limit"),
                c.spec("term hall status @limit"),
            ),
            "wave-move": (
                "confirm (second person), complete or cancel a wave",
                call(wv.move_wave, "code", "status", actor=True, kw={"on": "on"}),
                c.spec("=code status! on:default="),
            ),
            "team-add": (
                "register a team with squad, kit stock and pricing",
                call(
                    tm.add_team,
                    "code",
                    "institution",
                    "name",
                    "sport",
                    "squad_size",
                    "kit_sets",
                    "unit_cost",
                    "damage_bps",
                    actor=True,
                    money=("unit_cost",),
                ),
                c.spec(
                    "code! institution! name! sport! squad-size:int!",
                    "kit-sets:int! unit-cost! damage-bps:int!",
                ),
            ),
            "team-show": (
                "one team with fixtures and kit accounting",
                call(tm.team_detail, "code"),
                c.spec("=code"),
            ),
            "team-restock": (
                "add kit sets to stock, reasoned",
                call(tm.restock_team, "code", "sets", "reason", actor=True),
                c.spec("=code sets:int! reason!"),
            ),
            "fixture-add": (
                "schedule a fixture and the kit it needs",
                call(
                    fx.add_fixture,
                    "code",
                    "team",
                    "opponent",
                    "fixture_on",
                    "kits_needed",
                    actor=True,
                ),
                c.spec("code! team! opponent! fixture-on! kits-needed:int!"),
            ),
            "fixture-list": (
                "fixtures by team and status",
                call(fx.list_fixtures, "team", "status", "limit"),
                c.spec("team status @limit"),
            ),
        },
    )
    register_ops(group)
