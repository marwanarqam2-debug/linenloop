"""Hospitality command group: occupancy and banqueting leaves.

Towel, season and digest leaves live in
:mod:`linenloop.cli.hospitality_towels`; both register into the
single ``hospitality`` group. Money arguments are decimal strings
parsed exactly to cents; rates and milli-quantities are integers
named for their unit so no float crosses the boundary.

Exit-1 negatives: forecast variance/accuracy with missing
actuals, demand shortages, and outstanding event pieces.
Everything else that answers exits 0; unusable input exits 2.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    occupancy,
    occupancy_actuals,
    occupancy_demand,
    occupancy_lifecycle,
    occupancy_variance,
)
from linenloop.cli import common as c
from linenloop.cli import (
    hospitality_events,
    hospitality_packages,
    hospitality_seasons,
    hospitality_towels,
)

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted
LIMIT = c.LIMIT_ARG
PERIOD = c.PERIOD_ARGS


_forecast_create = c.call_handler(
    occupancy.create_forecast,
    "code",
    "customer",
    "site",
    "plant",
    "name",
    "period_start",
    "period_end",
    "source",
    "confidence_bps",
    actor=True,
)


_forecast_line = c.call_handler(
    occupancy.set_forecast_line,
    "code",
    "room_type",
    "stay_date",
    "occupied_rooms",
    "arrivals",
    "departures",
    "guests",
    "changeover_bps",
    actor=True,
)


_actual_record = c.call_handler(
    occupancy_actuals.record_actual,
    "customer",
    "site",
    "room_type",
    "stay_date",
    "occupied_rooms",
    "arrivals",
    "departures",
    "guests",
    "source",
    actor=True,
)


_variance = c.call_handler(
    occupancy_variance.forecast_variance, "code", negative_key="missing_actuals"
)


_accuracy = c.call_handler(
    occupancy_variance.forecast_accuracy,
    "customer",
    "site",
    "period_start",
    "period_end",
    negative_key="missing_actuals",
)


_shortages = c.call_handler(
    occupancy_demand.demand_shortages, "code", negative_key="shortage_items"
)


def _register_occupancy(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "forecast-create": (
                "create a draft occupancy forecast",
                _forecast_create,
                (
                    "code",
                    req("--customer"),
                    req("--site"),
                    req("--plant"),
                    req("--name"),
                    *PERIOD,
                    req("--source"),
                    int_arg("--confidence-bps"),
                ),
            ),
            "forecast-line": (
                "set one room-type night on a draft forecast",
                _forecast_line,
                (
                    "code",
                    req("--room-type"),
                    req("--stay-date"),
                    int_arg("--occupied-rooms"),
                    int_arg("--arrivals"),
                    int_arg("--departures"),
                    int_arg("--guests"),
                    int_arg("--changeover-bps"),
                ),
            ),
            "forecast-list": (
                "list occupancy forecasts",
                lambda db, a: (
                    occupancy.list_forecasts(db, a.customer, a.site, a.status, a.limit),
                    0,
                ),
                ("--customer", "--site", "--status", LIMIT),
            ),
            "forecast-show": (
                "show a forecast with its lines",
                lambda db, a: (occupancy.get_forecast(db, a.code), 0),
                ("code",),
            ),
            "forecast-publish": (
                "publish a draft forecast",
                c.code_handler(occupancy_lifecycle.publish_forecast),
                ("code",),
            ),
            "forecast-revise": (
                "copy a published forecast into a superseding draft",
                lambda db, a: (
                    occupancy_lifecycle.revise_forecast(db, c.actor_from(a), a.code, a.new_code),
                    0,
                ),
                ("code", req("--new-code")),
            ),
            "actual-record": (
                "record one room-type night actually sold",
                _actual_record,
                (
                    req("--customer"),
                    req("--site"),
                    req("--room-type"),
                    req("--stay-date"),
                    int_arg("--occupied-rooms"),
                    int_arg("--arrivals"),
                    int_arg("--departures"),
                    int_arg("--guests"),
                    req("--source"),
                ),
            ),
            "actual-correct": (
                "correct a recorded actual, with history",
                lambda db, a: (
                    occupancy_actuals.correct_actual(
                        db,
                        c.actor_from(a),
                        a.room_type,
                        a.stay_date,
                        a.occupied_rooms,
                        a.guests,
                        a.reason,
                    ),
                    0,
                ),
                (
                    req("--room-type"),
                    req("--stay-date"),
                    int_arg("--occupied-rooms"),
                    int_arg("--guests"),
                    req("--reason"),
                ),
            ),
            "forecast-variance": ("forecast versus actual per room-night", _variance, ("code",)),
            "forecast-accuracy": (
                "bias, MAE and MAPE for a site period",
                _accuracy,
                (req("--customer"), req("--site"), *PERIOD),
            ),
            "demand-derive": (
                "derive and freeze linen demand from a published forecast",
                lambda db, a: (
                    occupancy_demand.derive_demand(db, c.actor_from(a), a.code, a.forecast),
                    0,
                ),
                ("code", req("--forecast")),
            ),
            "demand-shortages": ("peak nightly demand versus stock held", _shortages, ("code",)),
        },
    )


def register(groups: SubParsers) -> None:
    group = c.add_group(groups, "hospitality", "occupancy, banqueting, towels, seasons")
    _register_occupancy(group)
    hospitality_packages.register_into(group)
    hospitality_events.register_into(group)
    hospitality_towels.register_into(group)
    hospitality_seasons.register_into(group)
