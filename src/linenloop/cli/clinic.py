"""Clinic command group: sites, programmes, packs, exchanges.

Money is entered as decimal dollars and parsed exactly to integer
cents; patient, client, visit and wearer references are synthetic
codes only. Exit 1 is the negative answer, carried by the
operations leaves (a failing compliance check, an unready
overview). Dates and moments decisions depend on are explicit
flags; nothing reads the clock. Quarantine, wearers, visits,
charges, compliance and the overview live in
:mod:`linenloop.cli.clinic_ops`, sharing this group.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    clinic_exchanges,
    clinic_packs,
    clinic_programmes,
    clinic_sites,
)
from linenloop.cli import common as c
from linenloop.cli.clinic_ops import register_ops

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
st, pg, pk, ex = clinic_sites, clinic_programmes, clinic_packs, clinic_exchanges


def register(groups: SubParsers) -> None:
    group = c.add_group(
        groups,
        "clinic",
        "dental and vet practices, ambulance services and care-at-home linen",
    )
    c.register_table(
        group,
        {
            "site-add": (
                "register a dental, vet, ambulance or care-at-home site",
                call(
                    st.add_site,
                    "code",
                    "name",
                    "kind",
                    "customer",
                    actor=True,
                    kw={
                        "chairs": "chairs",
                        "vehicles": "vehicles",
                        "carers": "carers",
                        "decon_sla_hours": "decon_sla_hours",
                        "sterile_shelf_days": "sterile_shelf_days",
                    },
                ),
                c.spec(
                    "code! name! kind! customer!",
                    "chairs:int=0 vehicles:int=0 carers:int=0",
                    "decon-sla-hours:int=24 sterile-shelf-days:int=30",
                ),
            ),
            "site-list": (
                "clinic sites by status and kind",
                call(st.list_sites, "status", "kind", "limit"),
                c.spec("status kind @limit"),
            ),
            "site-status": (
                "pause, resume or close a clinic site",
                call(st.set_site_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "unit-add": (
                "register a chair, surgery, vehicle or client home",
                call(
                    st.add_unit,
                    "code",
                    "site",
                    "kind",
                    "ref",
                    "capacity",
                    actor=True,
                ),
                c.spec("code! site! kind! ref! capacity:int!"),
            ),
            "unit-list": (
                "clinic units by site and status",
                call(st.list_units, "site", "status", "limit"),
                c.spec("site status @limit"),
            ),
            "unit-status": (
                "maintain, return or retire a clinic unit",
                call(st.set_unit_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "programme-add": (
                "define a priced linen programme for a site",
                call(
                    pg.add_programme,
                    "code",
                    "site",
                    "kind",
                    "name",
                    "starts_on",
                    "per_piece",
                    actor=True,
                    money=("per_piece",),
                    kw={"ends_on": "ends_on"},
                    money_kw={
                        "exchange_fee_cents": ("exchange_fee", "exchange fee"),
                        "decon_fee_cents": ("decon_fee", "decon fee"),
                        "minimum_cents": ("minimum", "period minimum"),
                    },
                ),
                c.spec(
                    "code! site! kind! name! starts-on! per-piece!",
                    "ends-on:default= exchange-fee:default=0.00",
                    "decon-fee:default=0.00 minimum:default=0.00",
                ),
            ),
            "programme-list": (
                "clinic programmes by site and status",
                call(pg.list_programmes, "site", "status", "limit"),
                c.spec("site status @limit"),
            ),
            "programme-show": (
                "one programme with pars and exchange totals",
                call(pg.programme_detail, "code"),
                c.spec("=code"),
            ),
            "programme-status": (
                "activate, pause, resume or end a programme",
                call(pg.set_programme_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "par-set": (
                "set a unit's stock par and floor for one item",
                call(
                    pg.set_par,
                    "programme",
                    "unit",
                    "item",
                    "par",
                    actor=True,
                    kw={"min_qty": "min"},
                ),
                c.spec("programme! unit! item! par:int! min:int=0"),
            ),
            "par-list": (
                "stock pars by programme and unit",
                call(pg.list_pars, "programme", "unit", "limit"),
                c.spec("programme unit @limit"),
            ),
            "pack-add": (
                "sterilise a pack onto a sterile-packs programme",
                call(
                    pk.add_pack,
                    "code",
                    "programme",
                    "kind",
                    "sterilised_on",
                    actor=True,
                    kw={"unit_code": "unit"},
                ),
                c.spec("code! programme! kind! sterilised-on! unit:default="),
            ),
            "pack-list": (
                "sterile packs by programme and status, soonest expiry first",
                call(pk.list_packs, "programme", "status", "limit"),
                c.spec("programme status @limit"),
            ),
            "pack-move": (
                "issue, use, return, quarantine, expire or destroy a pack",
                call(
                    pk.move_pack,
                    "code",
                    "status",
                    actor=True,
                    kw={"on": "on", "reference_code": "reference"},
                ),
                c.spec("=code status! on:default= reference:default="),
            ),
            "pack-expire-sweep": (
                "expire every sterile pack past its shelf date",
                call(pk.expire_sweep, "as_of", actor=True),
                c.spec("as-of!"),
            ),
            "exchange-record": (
                "record a delivery/collection exchange with item lines",
                call(
                    ex.record_exchange,
                    "code",
                    "programme",
                    "unit",
                    "kind",
                    "occurred_at",
                    "lines",
                    actor=True,
                    kw={"reference_code": "reference"},
                ),
                c.spec(
                    "code! programme! unit! kind! occurred-at! lines!",
                    "reference:default=",
                ),
            ),
            "exchange-list": (
                "clinic exchanges by programme and status",
                call(ex.list_exchanges, "programme", "status", "limit"),
                c.spec("programme status @limit"),
            ),
            "exchange-show": (
                "one exchange with its item lines",
                call(ex.get_exchange, "code"),
                c.spec("=code"),
            ),
            "exchange-reconcile": (
                "reconcile an exchange (second person when variance or flagged)",
                call(ex.reconcile_exchange, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "exchange-dispute": (
                "dispute a recorded exchange with a reason",
                call(ex.dispute_exchange, "code", "reason", actor=True),
                c.spec("=code reason!"),
            ),
            "outstanding": (
                "exact net stock held per programme, unit and item",
                call(ex.outstanding, "programme", "unit", "limit"),
                c.spec("programme unit @limit"),
            ),
        },
    )
    register_ops(group)
