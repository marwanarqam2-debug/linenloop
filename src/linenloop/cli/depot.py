"""Depot command group: transport and warehousing laundry.

Money flags are integer cents, ratios basis points, temperatures
deci-degrees Celsius and insulation milli-clo, named so
(``--deposit-cents``, ``--temp-max-deci-c``, ``--clo-milli``),
because charges and thermal ratings must be reproducible exactly
from the command line. Exit 1 is the negative answer: a rotation
in breach, a failed inspection, a towel shortage, a peak plan
short of kits, an overview not ready. Dates decisions depend on
are explicit flags; nothing reads the clock. One ``status`` leaf
moves every programme-shaped record (depot, shift, uniform, cold,
kit, welfare, peak) through its own transition table. Agency
kits, welfare, peak demand, charge runs and the overview live in
:mod:`linenloop.cli.depot_ops`, sharing this group.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    depot_agency,
    depot_cold_ops,
    depot_coldchain,
    depot_demand,
    depot_issues,
    depot_sites,
    depot_uniforms,
    depot_welfare,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.cli.depot_ops import register_ops
from linenloop.db import Database
from linenloop.errors import ValidationError

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
si, un, co, cop = depot_sites, depot_uniforms, depot_coldchain, depot_cold_ops

_STATUS_MOVERS = {
    "depot": si.set_depot_status,
    "shift": si.set_shift_status,
    "uniform": un.set_programme_status,
    "cold": co.set_programme_status,
    "kit": depot_agency.set_kit_status,
    "welfare": depot_welfare.set_service_status,
    "peak": depot_demand.set_plan_status,
}


def _status(db: Database, a: Args) -> Result:
    mover = _STATUS_MOVERS.get(str(a.kind).strip().lower())
    if mover is None:
        kinds = ", ".join(sorted(_STATUS_MOVERS))
        raise ValidationError(f"status kind must be one of {kinds}: {a.kind!r}")
    return mover(db, c.actor_from(a), a.code, a.status), 0


def _rotation(db: Database, a: Args) -> Result:
    result = cop.record_rotation(
        db,
        c.actor_from(a),
        a.code,
        a.programme,
        a.worker,
        a.shift_on,
        a.cycles,
        a.exposure_minutes,
        rest_minutes=a.rest_minutes,
    )
    return result, 1 if result["result"] == "breach" else 0


def _inspection(db: Database, a: Args) -> Result:
    result = cop.record_inspection(
        db,
        c.actor_from(a),
        a.code,
        a.programme,
        a.inspected_on,
        a.sample_count,
        failed_count=a.failed_count,
    )
    return result, 1 if result["result"] == "fail" else 0


def register(groups: SubParsers) -> None:
    group = c.add_group(
        groups,
        "depot",
        "transport and warehousing: depots, uniforms, cold chain, agency kits",
    )
    c.register_table(
        group,
        {
            "depot-add": (
                "draft a depot with doors, bays, lockers and showers",
                call(
                    si.add_depot,
                    "code",
                    "name",
                    "kind",
                    actor=True,
                    kw={
                        "region": "region",
                        "dock_doors": "dock_doors",
                        "yard_bays": "yard_bays",
                        "locker_count": "locker_count",
                        "shower_count": "shower_count",
                    },
                ),
                c.spec(
                    "code! name! kind! region dock-doors:int=0 yard-bays:int=0",
                    "locker-count:int=0 shower-count:int=0",
                ),
            ),
            "depot-list": (
                "depots by status and kind",
                call(si.list_depots, "status", "kind", "limit"),
                c.spec("status kind @limit"),
            ),
            "depot-show": (
                "one depot with shift patterns and sets needed",
                call(si.get_depot, "code"),
                c.spec("=code"),
            ),
            "shift-add": (
                "add a shift pattern to an active depot",
                call(
                    si.add_shift,
                    "code",
                    "depot",
                    "name",
                    "kind",
                    "starts_at",
                    "ends_at",
                    "weekdays",
                    "headcount",
                    actor=True,
                    kw={"sets_per_person": "sets_per_person"},
                ),
                c.spec(
                    "code! depot! name! kind! starts-at! ends-at! weekdays!",
                    "headcount:int! sets-per-person:int=1",
                ),
            ),
            "status": (
                "move a depot/shift/uniform/cold/kit/welfare/peak record",
                _status,
                c.spec("=code kind! status!"),
            ),
            "uniform-add": (
                "draft a driver/warehouse uniform programme",
                call(
                    un.add_programme,
                    "code",
                    "depot",
                    "role",
                    "name",
                    "sets_per_person",
                    "wash_cycle_days",
                    actor=True,
                ),
                c.spec(
                    "code! depot! role! name! sets-per-person:int!",
                    "wash-cycle-days:int!",
                ),
            ),
            "uniform-line-add": (
                "add a garment line to a draft uniform programme",
                call(
                    un.add_line,
                    "programme",
                    "garment",
                    "garment_name",
                    "qty_per_set",
                    actor=True,
                    kw={
                        "weekly_unit_charge_cents": "weekly_unit_charge_cents",
                        "replacement_unit_cents": "replacement_unit_cents",
                    },
                ),
                c.spec(
                    "programme! garment! garment-name! qty-per-set:int!",
                    "weekly-unit-charge-cents:int=0 replacement-unit-cents:int=0",
                ),
            ),
            "uniform-show": (
                "one uniform programme with garment lines and set economics",
                call(un.get_programme, "code"),
                c.spec("=code"),
            ),
            "issue-add": (
                "issue uniform sets to one wearer",
                call(
                    depot_issues.add_issue,
                    "code",
                    "programme",
                    "worker",
                    "worker_name",
                    "size",
                    "sets_issued",
                    "issued_on",
                    "due_back_on",
                    actor=True,
                ),
                c.spec(
                    "code! programme! worker! worker-name! size!",
                    "sets-issued:int! issued-on! due-back-on!",
                ),
            ),
            "issue-list": (
                "uniform issues by programme, worker and status",
                call(depot_issues.list_issues, "programme", "worker", "status", "limit"),
                c.spec("programme worker status @limit"),
            ),
            "issue-return": (
                "record sets returned and lost against an issue",
                call(
                    depot_issues.record_return,
                    "code",
                    "returned_sets",
                    "lost_sets",
                    "on",
                    actor=True,
                ),
                c.spec("=code returned-sets:int! lost-sets:int=0 on!"),
            ),
            "issue-close": (
                "close an accounted issue, waiving loss second-person",
                call(
                    depot_issues.close_issue,
                    "code",
                    "on",
                    actor=True,
                    kw={"waive_cents": "waive_cents"},
                ),
                c.spec("=code on! waive-cents:int=0"),
            ),
            "cold-add": (
                "draft a cold-chain programme for one zone",
                call(
                    co.add_programme,
                    "code",
                    "depot",
                    "name",
                    "zone",
                    "temp_min_deci_c",
                    "temp_max_deci_c",
                    "required_clo_milli",
                    "rotation_minutes",
                    "rest_minutes",
                    "inspection_interval_days",
                    actor=True,
                    kw={
                        "max_fail_bps": "max_fail_bps",
                        "weekly_charge_cents": "weekly_charge_cents",
                    },
                ),
                c.spec(
                    "code! depot! name! zone! temp-min-deci-c:int!",
                    "temp-max-deci-c:int! required-clo-milli:int!",
                    "rotation-minutes:int! rest-minutes:int!",
                    "inspection-interval-days:int! max-fail-bps:int=0",
                    "weekly-charge-cents:int=0",
                ),
            ),
            "cold-garment-add": (
                "add a rated garment to a draft cold programme",
                call(
                    co.add_garment,
                    "programme",
                    "garment",
                    "garment_name",
                    "clo_milli",
                    actor=True,
                    kw={
                        "qty_per_wearer": "qty_per_wearer",
                        "replacement_cents": "replacement_cents",
                    },
                ),
                c.spec(
                    "programme! garment! garment-name! clo-milli:int!",
                    "qty-per-wearer:int=1 replacement-cents:int=0",
                ),
            ),
            "cold-show": (
                "one cold programme with garments, clo headroom, inspection due",
                call(co.get_programme, "code"),
                c.spec("=code"),
            ),
            "rotation-record": (
                "record a cold exposure rotation (exit 1 on breach)",
                _rotation,
                c.spec(
                    "code! programme! worker! shift-on! cycles:int!",
                    "exposure-minutes:int! rest-minutes:int=0",
                ),
            ),
            "inspection-record": (
                "record a cold ensemble inspection (exit 1 on fail)",
                _inspection,
                c.spec(
                    "code! programme! inspected-on! sample-count:int!",
                    "failed-count:int=0",
                ),
            ),
        },
    )
    register_ops(group)
