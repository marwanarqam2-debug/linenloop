"""Banqueting package leaves for the hospitality group."""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import event_packages
from linenloop.cli import common as c
from linenloop.money import parse_cents

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted


def _opt_int(name: str) -> c.ArgSpec:
    return (name, {"type": int})


_package_create = c.call_handler(
    event_packages.create_package,
    "code",
    "name",
    "kind",
    "base_price",
    "min_guests",
    "max_guests",
    "setup_fee",
    "teardown_fee",
    "damage_fee",
    actor=True,
    money=(
        ("base_price", "base price per guest"),
        ("setup_fee", "setup fee"),
        ("teardown_fee", "teardown fee"),
        ("damage_fee", "damage fee per piece"),
    ),
    kw={"customer_code": "customer", "valid_from": "valid_from", "valid_to": "valid_to"},
)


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
