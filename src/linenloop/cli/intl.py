"""International operations command group: registry, lanes, transfers.

Money flags are decimal USD parsed exactly to cents (``--unit-value
12.50``); duty rates are basis points. Exit 1 is the negative
answer: a duty quote with no rate in force, a window not scheduled
or empty after DST adjustment, window conflicts on a date, an
incomplete language pack, a render that fell back to English, a
compliance overview or report carrying gaps. Dates that figures
depend on are explicit flags, never the wall clock.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    intl_countries,
    intl_declarations,
    intl_tariffs,
    intl_transfer_flow,
    intl_transfers,
)
from linenloop.cli import common as c
from linenloop.cli import intl_ops

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg = c.required, c.integer
LIMIT = c.LIMIT_ARG
ct, tf, tr, dc = intl_countries, intl_tariffs, intl_transfers, intl_declarations
call = c.call_handler


def register(groups: SubParsers) -> None:
    group = c.add_group(
        groups,
        "intl",
        "International operations: countries, tariffs, transfers, customs, languages",
    )
    c.register_table(
        group,
        {
            "region-add": (
                "add a reporting region",
                call(ct.add_region, "code", "name", actor=True),
                (req("--code"), req("--name")),
            ),
            "country-add": (
                "add a country (ISO, currency, language, timezone as data)",
                call(
                    ct.add_country,
                    "code",
                    "name",
                    "region",
                    "iso2",
                    "currency",
                    "default_language",
                    "timezone",
                    actor=True,
                ),
                (
                    req("--code"),
                    req("--name"),
                    req("--region"),
                    req("--iso2"),
                    req("--currency"),
                    req("--default-language"),
                    req("--timezone"),
                ),
            ),
            "country-list": (
                "countries, optionally by region or status",
                call(ct.list_countries, "region", "status", "limit"),
                ("--region", "--status", LIMIT),
            ),
            "country-show": (
                "one country with assignment and transfer counts",
                call(ct.country_summary, "code"),
                ("code",),
            ),
            "assignment-add": (
                "assign a plant to a country in a role from a date",
                call(
                    ct.add_assignment,
                    "code",
                    "plant",
                    "country",
                    "role",
                    "timezone",
                    "effective_from",
                    "effective_to",
                    actor=True,
                ),
                (
                    req("--code"),
                    req("--plant"),
                    req("--country"),
                    req("--role"),
                    req("--timezone"),
                    req("--effective-from"),
                    c.defaulted("--effective-to", ""),
                ),
            ),
            "assignment-list": (
                "plant assignments by plant, country or status",
                call(ct.list_assignments, "plant", "country", "status", "limit"),
                ("--plant", "--country", "--status", LIMIT),
            ),
            "assignment-end": (
                "end a plant assignment on its last effective day",
                call(ct.end_assignment, "code", "on", "reason", actor=True),
                ("code", req("--on"), req("--reason")),
            ),
            "commodity-add": (
                "add a commodity code with its duty unit",
                call(tf.add_commodity, "code", "description", "unit", actor=True),
                (req("--code"), req("--description"), req("--unit")),
            ),
            "tariff-add": (
                "price a lane from a date (bps + specific + minimum duty)",
                call(
                    tf.add_tariff,
                    "code",
                    "origin_country",
                    "dest_country",
                    "commodity",
                    "rate_bps",
                    "specific",
                    "minimum",
                    "effective_from",
                    "effective_to",
                    "source",
                    actor=True,
                    money=(
                        ("specific", "specific duty per unit"),
                        ("minimum", "minimum duty"),
                    ),
                ),
                (
                    req("--code"),
                    req("--origin-country"),
                    req("--dest-country"),
                    req("--commodity"),
                    int_arg("--rate-bps"),
                    req("--specific"),
                    req("--minimum"),
                    req("--effective-from"),
                    c.defaulted("--effective-to", ""),
                    req("--source"),
                ),
            ),
            "tariff-list": (
                "tariff rates by lane or commodity",
                call(
                    tf.list_tariffs,
                    "origin_country",
                    "dest_country",
                    "commodity",
                    "limit",
                ),
                ("--origin-country", "--dest-country", "--commodity", LIMIT),
            ),
            "duty-quote": (
                "quote duty for one line (exit 1 when no rate is in force)",
                call(
                    tf.duty_quote,
                    "origin_country",
                    "dest_country",
                    "commodity",
                    "quantity",
                    "unit_value",
                    "on",
                    money=(("unit_value", "unit value"),),
                    negative_unless_key="found",
                ),
                (
                    req("--origin-country"),
                    req("--dest-country"),
                    req("--commodity"),
                    int_arg("--quantity"),
                    req("--unit-value"),
                    req("--on"),
                ),
            ),
            "transfer-create": (
                "create a cross-border transfer in draft",
                call(
                    tr.create_transfer,
                    "code",
                    "origin_plant",
                    "dest_plant",
                    "origin_country",
                    "dest_country",
                    "ship_on",
                    "expected_on",
                    actor=True,
                ),
                (
                    req("--code"),
                    req("--origin-plant"),
                    req("--dest-plant"),
                    req("--origin-country"),
                    req("--dest-country"),
                    req("--ship-on"),
                    req("--expected-on"),
                ),
            ),
            "transfer-line-add": (
                "add a declared line to a draft transfer",
                call(
                    tr.add_transfer_line,
                    "code",
                    "item",
                    "commodity",
                    "quantity",
                    "unit_value",
                    actor=True,
                    money=(("unit_value", "unit value"),),
                ),
                (
                    "code",
                    req("--item"),
                    req("--commodity"),
                    int_arg("--quantity"),
                    req("--unit-value"),
                ),
            ),
            "transfer-show": (
                "one transfer with lines, duty snapshots and events",
                call(tr.get_transfer, "code"),
                ("code",),
            ),
            "transfer-list": (
                "transfers by status or destination country",
                call(tr.list_transfers, "status", "dest_country", "limit"),
                ("--status", "--dest-country", LIMIT),
            ),
            "transfer-declare": (
                "price lines at the ship-date tariff and declare",
                call(intl_transfer_flow.declare_transfer, "code", "on", actor=True),
                ("code", req("--on")),
            ),
            "transfer-advance": (
                "move a transfer along its state machine",
                call(intl_transfer_flow.advance_transfer, "code", "to", "on", "note", actor=True),
                ("code", req("--to"), req("--on"), c.defaulted("--note", "")),
            ),
            "declaration-create": (
                "create a customs declaration snapshotting a transfer",
                call(dc.create_declaration, "code", "transfer", actor=True),
                (req("--code"), req("--transfer")),
            ),
            "declaration-show": (
                "one customs declaration with its events",
                call(dc.get_declaration, "code"),
                ("code",),
            ),
            "declaration-decide": (
                "file, accept, hold, release or reject a declaration",
                call(
                    dc.decide_declaration,
                    "code",
                    "outcome",
                    "on",
                    "broker_ref",
                    "note",
                    actor=True,
                ),
                (
                    "code",
                    req("--outcome"),
                    req("--on"),
                    c.defaulted("--broker-ref", ""),
                    c.defaulted("--note", ""),
                ),
            ),
        },
    )
    intl_ops.register_ops(group)
