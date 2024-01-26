"""Banqueting package leaves for the hospitality group."""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import event_packages
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.money import parse_cents

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted


def _opt_int(name: str) -> c.ArgSpec:
    return (name, {"type": int})


def _package_create(db: Database, a: Args) -> Result:
    return event_packages.create_package(
        db,
        c.actor_from(a),
        a.code,
        a.name,
        a.kind,
        parse_cents(a.base_price, "base price per guest"),
        a.min_guests,
        a.max_guests,
        parse_cents(a.setup_fee, "setup fee"),
        parse_cents(a.teardown_fee, "teardown fee"),
        parse_cents(a.damage_fee, "damage fee per piece"),
        customer_code=a.customer,
        valid_from=a.valid_from,
        valid_to=a.valid_to,
    ), 0


def register_into(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "package-create": (
                "create a banqueting linen package",
                _package_create,
                (
                    "code",
                    req("--name"),
                    req("--kind"),
                    req("--base-price"),
                    int_arg("--min-guests"),
                    _opt_int("--max-guests"),
                    dft("--setup-fee", "0.00"),
                    dft("--teardown-fee", "0.00"),
                    dft("--damage-fee", "0.00"),
                    "--customer",
                    "--valid-from",
                    "--valid-to",
                ),
            ),
            "package-line": (
                "set a package item recipe per guest",
                lambda db, a: (
                    event_packages.set_package_line(
                        db,
                        c.actor_from(a),
                        a.code,
                        a.item,
                        a.qty_per_guest_milli,
                        parse_cents(a.unit_price, "unit price"),
                        a.spare_bps,
                    ),
                    0,
                ),
                (
                    "code",
                    req("--item"),
                    int_arg("--qty-per-guest-milli"),
                    req("--unit-price"),
                    int_arg("--spare-bps"),
                ),
            ),
            "package-show": (
                "show a package with its lines",
                lambda db, a: (event_packages.get_package(db, a.code), 0),
                ("code",),
            ),
        },
    )
