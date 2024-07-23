"""Catering command group: restaurant groups, programmes, chef wear.

Money arguments are decimal strings parsed exactly to cents; dates
and shares are explicit wherever a figure depends on them. Exit 1
is the negative answer: a split preview that cannot be billed is
an error (2), but overdue chef exchanges and service days with
missing pieces are findings (1). Hygiene, soil, loss, seasons and
billing leaves live in :mod:`linenloop.cli.catering_ops`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import fb_chef, fb_groups, fb_programmes, fb_service
from linenloop.cli import catering_ops
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg = c.required, c.integer
LIMIT = c.LIMIT_ARG


_group_add = c.call_handler(
    fb_groups.add_group,
    "code",
    "name",
    "billing_customer",
    "fixed_fee",
    actor=True,
    money=(("fixed_fee", "fixed fee"),),
)


_group_list = c.call_handler(fb_groups.list_groups, "status", "limit")


def _group_show(db: Database, a: Args) -> Result:
    group = fb_groups.get_group(db, a.code)
    return group, 0 if group["shares_complete"] or not group["active_members"] else 1


_group_status = c.call_handler(fb_groups.set_group_status, "code", "status", actor=True)


_member_add = c.call_handler(
    fb_groups.add_group_member, "code", "customer", "site", "share_bps", "joined_on", actor=True
)


_member_leave = c.call_handler(
    fb_groups.remove_group_member, "code", "customer", "site", "left_on", actor=True
)


_split_preview = c.call_handler(
    fb_groups.split_preview, "code", "amount", money=(("amount", "amount"),)
)


_programme_add = c.call_handler(
    fb_programmes.add_programme,
    "code",
    "customer",
    "site",
    "name",
    "style",
    "covers",
    "par_days",
    "weekdays",
    "starts_on",
    actor=True,
    kw={"contract_code": "contract", "ends_on": "ends_on"},
)


_programme_list = c.call_handler(fb_programmes.list_programmes, "status", "customer", "limit")


_programme_show = c.call_handler(fb_programmes.get_programme, "code")


_programme_status = c.call_handler(fb_programmes.set_programme_status, "code", "status", actor=True)


_programme_line = c.call_handler(
    fb_programmes.set_programme_line,
    "code",
    "item",
    "role",
    "milli_per_cover",
    "buffer_bps",
    actor=True,
)


_programme_line_remove = c.call_handler(
    fb_programmes.remove_programme_line, "code", "item", "role", actor=True
)


_programme_covers = c.call_handler(fb_programmes.set_covers, "code", "covers", "reason", actor=True)


_programme_par = c.call_handler(
    fb_programmes.par_report, "code", negative_unless_key="par_total_pieces"
)


def _service_record(db: Database, a: Args) -> Result:
    day = fb_service.record_service_day(
        db, c.actor_from(a), a.code, a.programme, a.on, a.covers, a.issued
    )
    return day, 1 if day["issue_variance_pieces"] < 0 else 0


_service_close = c.call_handler(
    fb_service.close_service_day,
    "code",
    "soiled",
    "clean",
    "missing",
    actor=True,
    negative_key="missing_pieces",
)


def _service_days(db: Database, a: Args) -> Result:
    rows = fb_service.list_service_days(db, a.programme, a.status, a.limit)
    return rows, 1 if any(r["status"] == "open" or r["missing_pieces"] for r in rows) else 0


def _chef_assign(db: Database, a: Args) -> Result:
    return fb_chef.add_assignment(
        db,
        c.actor_from(a),
        a.code,
        a.customer,
        a.site,
        a.wearer,
        a.item,
        a.role,
        a.size,
        a.sets,
        a.cycle_days,
        a.starts_on,
        personalisation=a.personalisation or "",
        programme_code=a.programme,
    ), 0


_chef_list = c.call_handler(fb_chef.list_assignments, "status", "site", "limit")


def _chef_show(db: Database, a: Args) -> Result:
    row = fb_chef.get_assignment(db, a.code, a.as_of)
    return row, 1 if row.get("exchange_overdue") else 0


_chef_status = c.call_handler(fb_chef.set_assignment_status, "code", "status", actor=True)


_chef_size = c.call_handler(fb_chef.change_size, "code", "size", "reason", actor=True)


_chef_exchange = c.call_handler(
    fb_chef.record_exchange,
    "code",
    "on",
    "soiled",
    "clean",
    actor=True,
    negative_key=("exchange", "missing_sets"),
)


def _chef_overdue(db: Database, a: Args) -> Result:
    rows = fb_chef.overdue_exchanges(db, a.as_of, a.limit)
    return rows, 1 if rows else 0


def register(groups: SubParsers) -> None:
    group = c.add_group(groups, "catering", "restaurant linen, chef wear, hygiene, group billing")
    c.register_table(
        group,
        {
            "group-add": (
                "open a restaurant group",
                _group_add,
                ("code", req("--name"), req("--billing-customer"), req("--fixed-fee")),
            ),
            "group-list": ("list restaurant groups", _group_list, (("--status", {}), LIMIT)),
            "group-show": ("show a group and its members", _group_show, ("code",)),
            "group-status": ("move a group to a status", _group_status, ("code", req("--status"))),
            "group-member-add": (
                "add a member site",
                _member_add,
                (
                    "code",
                    req("--customer"),
                    req("--site"),
                    int_arg("--share-bps"),
                    req("--joined-on"),
                ),
            ),
            "group-member-leave": (
                "remove a member site",
                _member_leave,
                ("code", req("--customer"), req("--site"), req("--left-on")),
            ),
            "group-split-preview": (
                "preview a central split",
                _split_preview,
                ("code", req("--amount")),
            ),
            "programme-add": (
                "open a restaurant programme",
                _programme_add,
                (
                    "code",
                    req("--customer"),
                    req("--site"),
                    req("--name"),
                    req("--style"),
                    int_arg("--covers"),
                    int_arg("--par-days"),
                    req("--weekdays"),
                    req("--starts-on"),
                    ("--contract", {}),
                    ("--ends-on", {}),
                ),
            ),
            "programme-list": (
                "list programmes",
                _programme_list,
                (("--status", {}), ("--customer", {}), LIMIT),
            ),
            "programme-show": ("show a programme with par", _programme_show, ("code",)),
            "programme-status": (
                "move a programme to a status",
                _programme_status,
                ("code", req("--status")),
            ),
            "programme-line-set": (
                "set a programme set line",
                _programme_line,
                (
                    "code",
                    req("--item"),
                    req("--role"),
                    int_arg("--milli-per-cover"),
                    int_arg("--buffer-bps"),
                ),
            ),
            "programme-line-remove": (
                "remove a programme line",
                _programme_line_remove,
                ("code", req("--item"), req("--role")),
            ),
            "programme-covers": (
                "restate expected covers",
                _programme_covers,
                ("code", int_arg("--covers"), req("--reason")),
            ),
            "programme-par": ("par report for a programme", _programme_par, ("code",)),
            "service-day-record": (
                "record a daily service day",
                _service_record,
                ("code", req("--programme"), req("--on"), int_arg("--covers"), int_arg("--issued")),
            ),
            "service-day-close": (
                "close a service day",
                _service_close,
                ("code", int_arg("--soiled"), int_arg("--clean"), int_arg("--missing")),
            ),
            "service-days": (
                "list service days",
                _service_days,
                (("--programme", {}), ("--status", {}), LIMIT),
            ),
            "chef-assign": (
                "assign chef wear sets",
                _chef_assign,
                (
                    "code",
                    req("--customer"),
                    req("--site"),
                    req("--wearer"),
                    req("--item"),
                    req("--role"),
                    req("--size"),
                    int_arg("--sets"),
                    int_arg("--cycle-days"),
                    req("--starts-on"),
                    ("--personalisation", {}),
                    ("--programme", {}),
                ),
            ),
            "chef-list": (
                "list chef assignments",
                _chef_list,
                (("--status", {}), ("--site", {}), LIMIT),
            ),
            "chef-show": ("show a chef assignment", _chef_show, ("code", req("--as-of"))),
            "chef-status": ("move a chef assignment", _chef_status, ("code", req("--status"))),
            "chef-size": (
                "change a chef size",
                _chef_size,
                ("code", req("--size"), req("--reason")),
            ),
            "chef-exchange": (
                "exchange soiled chef sets",
                _chef_exchange,
                ("code", req("--on"), int_arg("--soiled"), int_arg("--clean")),
            ),
            "chef-overdue": ("chef exchanges overdue", _chef_overdue, (req("--as-of"), LIMIT)),
        },
    )
    catering_ops.register(group)
