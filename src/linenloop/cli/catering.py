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
from linenloop.money import parse_cents

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg = c.required, c.integer
LIMIT = c.LIMIT_ARG


def _group_add(db: Database, a: Args) -> Result:
    return fb_groups.add_group(
        db,
        c.actor_from(a),
        a.code,
        a.name,
        a.billing_customer,
        parse_cents(a.fixed_fee, "fixed fee"),
    ), 0


def _group_list(db: Database, a: Args) -> Result:
    return fb_groups.list_groups(db, a.status, a.limit), 0


def _group_show(db: Database, a: Args) -> Result:
    group = fb_groups.get_group(db, a.code)
    return group, 0 if group["shares_complete"] or not group["active_members"] else 1


def _group_status(db: Database, a: Args) -> Result:
    return fb_groups.set_group_status(db, c.actor_from(a), a.code, a.status), 0


def _member_add(db: Database, a: Args) -> Result:
    return fb_groups.add_group_member(
        db, c.actor_from(a), a.code, a.customer, a.site, a.share_bps, a.joined_on
    ), 0


def _member_leave(db: Database, a: Args) -> Result:
    return fb_groups.remove_group_member(
        db, c.actor_from(a), a.code, a.customer, a.site, a.left_on
    ), 0


def _split_preview(db: Database, a: Args) -> Result:
    return fb_groups.split_preview(db, a.code, parse_cents(a.amount, "amount")), 0


def _programme_add(db: Database, a: Args) -> Result:
    return fb_programmes.add_programme(
        db,
        c.actor_from(a),
        a.code,
        a.customer,
        a.site,
        a.name,
        a.style,
        a.covers,
        a.par_days,
        a.weekdays,
        a.starts_on,
        contract_code=a.contract,
        ends_on=a.ends_on,
    ), 0


def _programme_list(db: Database, a: Args) -> Result:
    return fb_programmes.list_programmes(db, a.status, a.customer, a.limit), 0


def _programme_show(db: Database, a: Args) -> Result:
    return fb_programmes.get_programme(db, a.code), 0


def _programme_status(db: Database, a: Args) -> Result:
    return fb_programmes.set_programme_status(db, c.actor_from(a), a.code, a.status), 0


def _programme_line(db: Database, a: Args) -> Result:
    return fb_programmes.set_programme_line(
        db, c.actor_from(a), a.code, a.item, a.role, a.milli_per_cover, a.buffer_bps
    ), 0


def _programme_line_remove(db: Database, a: Args) -> Result:
    return fb_programmes.remove_programme_line(db, c.actor_from(a), a.code, a.item, a.role), 0


def _programme_covers(db: Database, a: Args) -> Result:
    return fb_programmes.set_covers(db, c.actor_from(a), a.code, a.covers, a.reason), 0


def _programme_par(db: Database, a: Args) -> Result:
    report = fb_programmes.par_report(db, a.code)
    return report, 0 if report["par_total_pieces"] else 1


def _service_record(db: Database, a: Args) -> Result:
    day = fb_service.record_service_day(
        db, c.actor_from(a), a.code, a.programme, a.on, a.covers, a.issued
    )
    return day, 1 if day["issue_variance_pieces"] < 0 else 0


def _service_close(db: Database, a: Args) -> Result:
    day = fb_service.close_service_day(db, c.actor_from(a), a.code, a.soiled, a.clean, a.missing)
    return day, 1 if day["missing_pieces"] else 0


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


def _chef_list(db: Database, a: Args) -> Result:
    return fb_chef.list_assignments(db, a.status, a.site, a.limit), 0


def _chef_show(db: Database, a: Args) -> Result:
    row = fb_chef.get_assignment(db, a.code, a.as_of)
    return row, 1 if row.get("exchange_overdue") else 0


def _chef_status(db: Database, a: Args) -> Result:
    return fb_chef.set_assignment_status(db, c.actor_from(a), a.code, a.status), 0


def _chef_size(db: Database, a: Args) -> Result:
    return fb_chef.change_size(db, c.actor_from(a), a.code, a.size, a.reason), 0


def _chef_exchange(db: Database, a: Args) -> Result:
    row = fb_chef.record_exchange(db, c.actor_from(a), a.code, a.on, a.soiled, a.clean)
    return row, 1 if row["exchange"]["missing_sets"] else 0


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
