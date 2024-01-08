"""Healthcare command group: protocols, compliance, pack types.

Pack, theatre and outbreak leaves live in sibling modules; all
register into the single ``healthcare`` group. Money enters as
decimal amounts parsed to integer cents exactly. Exit 1: protocols
due audit and failed/open compliance checks. Exit 2: typed errors."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from linenloop import (
    healthcare_reports,
    pack_types,
    protocol_compliance,
    ward_protocols,
)
from linenloop.cli import common as c
from linenloop.cli import healthcare_ops, healthcare_outbreak, healthcare_packs
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.money import parse_cents

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft, flg = c.required, c.integer, c.defaulted, c.flag
LIMIT = c.LIMIT_ARG


def _status_leaf(
    fn: Callable[[Database, str, str, str], object],
) -> c.Handler:
    """Adapt a (db, actor, code, status) domain call to a leaf."""

    def handle(db: Database, a: Args) -> Result:
        return fn(db, c.actor_from(a), a.code, a.status), 0

    return handle


def _protocol_create(db: Database, a: Args) -> Result:
    return ward_protocols.create_protocol(
        db,
        c.actor_from(a),
        a.code,
        a.customer,
        a.ward_type,
        a.name,
        a.program,
        a.beds,
        a.change_hours,
        a.turnaround_hours,
        a.effective_from,
        site_code=a.site,
        barrier_required=a.barrier,
        sterile_required=a.sterile,
        enhanced=a.enhanced,
        surcharge_cents_per_kg=parse_cents(a.surcharge, "surcharge"),
        audit_interval_days=a.audit_days,
    ), 0


def _compliance_run(db: Database, a: Args) -> Result:
    row = protocol_compliance.run_compliance_check(
        db,
        c.actor_from(a),
        a.code,
        a.protocol,
        a.checked_at,
        delivery_code=a.delivery,
        wash_batch_code=a.batch,
        outbreak_code=a.outbreak,
        notes=a.notes or "",
    )
    return row, 1 if row["result"] == "fail" else 0


def _compliance_show(db: Database, a: Args) -> Result:
    row = protocol_compliance.get_compliance_check(db, a.code)
    findings = protocol_compliance.list_findings(db, check_code=a.code)
    return {**row, "findings": findings}, 1 if int(row["open_findings"]) else 0


def _pack_type_create(db: Database, a: Args) -> Result:
    return pack_types.create_pack_type(
        db,
        c.actor_from(a),
        a.code,
        a.name,
        a.method,
        a.shelf_life_days,
        parse_cents(a.price, "price"),
        storage_min_c_x10=a.storage_min,
        storage_max_c_x10=a.storage_max,
        description=a.description or "",
    ), 0


def _register_protocols(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "protocol-create": (
                "declare a ward linen protocol",
                _protocol_create,
                (
                    req("--code"),
                    req("--customer"),
                    "--site",
                    req("--ward-type"),
                    req("--name"),
                    req("--program"),
                    int_arg("--beds"),
                    int_arg("--change-hours"),
                    int_arg("--turnaround-hours"),
                    req("--effective-from"),
                    flg("--barrier"),
                    flg("--sterile"),
                    flg("--enhanced"),
                    dft("--surcharge", "0"),
                    int_arg("--audit-days", 30),
                ),
            ),
            "protocol-line": (
                "set a protocol item requirement",
                lambda db, a: (
                    ward_protocols.set_protocol_requirement(
                        db,
                        c.actor_from(a),
                        a.code,
                        a.item,
                        a.quantity_per_day,
                        a.min_stock,
                        sterile_item=a.sterile,
                    ),
                    0,
                ),
                (
                    "code",
                    req("--item"),
                    int_arg("--quantity-per-day"),
                    int_arg("--min-stock"),
                    flg("--sterile"),
                ),
            ),
            "protocol-list": (
                "list ward protocols",
                lambda db, a: (
                    ward_protocols.list_protocols(
                        db, a.customer, a.ward_type, a.status, True if a.enhanced else None, a.limit
                    ),
                    0,
                ),
                ("--customer", "--ward-type", "--status", flg("--enhanced"), LIMIT),
            ),
            "protocol-show": (
                "show a protocol and its requirements",
                lambda db, a: (
                    {
                        **ward_protocols.get_protocol(db, a.code),
                        "requirements": ward_protocols.list_protocol_requirements(db, a.code),
                    },
                    0,
                ),
                ("code",),
            ),
            "protocol-status": (
                "move a protocol to a status",
                _status_leaf(ward_protocols.set_protocol_status),
                ("code", req("--status")),
            ),
            "protocol-due": (
                "active protocols due a compliance audit",
                lambda db, a: c.negative(healthcare_reports.protocols_due_audit(db, a.as_of)),
                (req("--as-of"),),
            ),
        },
    )


def _register_compliance(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "compliance-run": (
                "judge a delivery/batch against a protocol",
                _compliance_run,
                (
                    req("--code"),
                    req("--protocol"),
                    req("--checked-at"),
                    "--delivery",
                    "--batch",
                    "--outbreak",
                    "--notes",
                ),
            ),
            "compliance-list": (
                "list compliance checks",
                lambda db, a: (
                    protocol_compliance.list_compliance_checks(
                        db, a.protocol, a.result, a.status, a.limit
                    ),
                    0,
                ),
                ("--protocol", "--result", "--status", LIMIT),
            ),
            "compliance-show": ("show a check and its findings", _compliance_show, ("code",)),
            "finding-resolve": (
                "resolve or accept one finding",
                lambda db, a: (
                    protocol_compliance.resolve_finding(
                        db, c.actor_from(a), a.finding, a.decision, a.resolution
                    ),
                    0,
                ),
                (int_arg("--finding"), req("--decision"), req("--resolution")),
            ),
        },
    )


def _register_pack_types(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "pack-type-create": (
                "declare a sterile pack type",
                _pack_type_create,
                (
                    req("--code"),
                    req("--name"),
                    req("--method"),
                    int_arg("--shelf-life-days"),
                    req("--price"),
                    int_arg("--storage-min", 150),
                    int_arg("--storage-max", 250),
                    "--description",
                ),
            ),
            "pack-type-line": (
                "set a pack type content line",
                lambda db, a: (
                    pack_types.set_pack_type_line(db, c.actor_from(a), a.code, a.item, a.quantity),
                    0,
                ),
                ("code", req("--item"), int_arg("--quantity")),
            ),
            "pack-type-list": (
                "list sterile pack types",
                lambda db, a: (pack_types.list_pack_types(db, a.method, a.status, a.limit), 0),
                ("--method", "--status", LIMIT),
            ),
            "pack-type-status": (
                "move a pack type to a status",
                _status_leaf(pack_types.set_pack_type_status),
                ("code", req("--status")),
            ),
        },
    )


def register(groups: SubParsers) -> None:
    group = c.add_group(
        groups,
        "healthcare",
        "hospital protocols, sterile packs, theatre cases and outbreaks",
    )
    _register_protocols(group)
    _register_compliance(group)
    _register_pack_types(group)
    healthcare_packs.register(group)
    healthcare_ops.register(group)
    healthcare_outbreak.register(group)
