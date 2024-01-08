"""Healthcare pack leaves: packs, sterilisation cycles, recalls."""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    pack_maintenance,
    pack_recall_decisions,
    pack_recalls,
    sterile_packs,
    sterilisation,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.errors import ValidationError
from linenloop.money import parse_cents

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft, flg = c.required, c.integer, c.defaulted, c.flag
LIMIT = c.LIMIT_ARG


def _pack_codes(text: str) -> list[str]:
    codes = [part.strip() for part in text.split(",")]
    if not codes or any(not code for code in codes):
        raise ValidationError(f"--packs looks like PACK-1,PACK-2: {text!r}")
    return codes


def _cycle_create(db: Database, a: Args) -> Result:
    return sterilisation.create_cycle(
        db,
        c.actor_from(a),
        a.code,
        a.method,
        a.steriliser,
        a.started_at,
        _pack_codes(a.packs),
        a.capacity,
    ), 0


def _cycle_complete(db: Database, a: Args) -> Result:
    row = sterilisation.complete_cycle(
        db,
        c.actor_from(a),
        a.code,
        a.finished_at,
        a.temperature,
        a.pressure,
        a.duration,
        a.indicator,
        cost_cents=parse_cents(a.cost, "cost"),
        failure_reason=a.failure_reason or "",
    )
    return row, 1 if row["status"] == "failed" else 0


def _recall_create(db: Database, a: Args) -> Result:
    return pack_recalls.initiate_recall(
        db,
        c.actor_from(a),
        a.code,
        a.reason,
        a.severity,
        a.initiated_at,
        cycle_code=a.cycle,
        pack_type_code=a.pack_type,
        customer_code=a.customer,
        sterilised_from=a.sterilised_from,
        sterilised_to=a.sterilised_to,
    ), 0


def _recall_show(db: Database, a: Args) -> Result:
    row = pack_recalls.get_recall(db, a.code)
    lines = pack_recalls.list_recall_lines(db, a.code)
    return {**row, "lines": lines}, 1 if int(row["undecided_lines"]) else 0


def _register_packs(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "pack-assemble": (
                "assemble one sterile pack",
                lambda db, a: (
                    sterile_packs.assemble_pack(
                        db,
                        c.actor_from(a),
                        a.code,
                        a.pack_type,
                        a.assembled_on,
                        wash_batch_code=a.batch,
                    ),
                    0,
                ),
                (req("--code"), req("--pack-type"), req("--assembled-on"), "--batch"),
            ),
            "pack-list": (
                "list sterile packs",
                lambda db, a: (
                    sterile_packs.list_packs(db, a.status, a.pack_type, a.customer, a.limit),
                    0,
                ),
                ("--status", "--pack-type", "--customer", LIMIT),
            ),
            "pack-issue": (
                "issue a sterile pack to a hospital",
                lambda db, a: (
                    sterile_packs.issue_pack(
                        db,
                        c.actor_from(a),
                        a.code,
                        a.customer,
                        a.issued_at,
                        site_code=a.site,
                        delivery_code=a.delivery,
                    ),
                    0,
                ),
                ("code", req("--customer"), "--site", req("--issued-at"), "--delivery"),
            ),
            "pack-return": (
                "return an issued or opened pack",
                lambda db, a: (
                    sterile_packs.return_pack(
                        db, c.actor_from(a), a.code, a.returned_at, a.seal_intact
                    ),
                    0,
                ),
                ("code", req("--returned-at"), flg("--seal-intact")),
            ),
            "pack-reprocess": (
                "send a pack back through the wash",
                lambda db, a: (
                    pack_maintenance.reprocess_pack(db, c.actor_from(a), a.code, a.batch, a.at),
                    0,
                ),
                ("code", req("--batch"), req("--at")),
            ),
            "pack-quarantine": (
                "quarantine one pack",
                lambda db, a: (
                    pack_maintenance.quarantine_pack(db, c.actor_from(a), a.code, a.reason, a.at),
                    0,
                ),
                ("code", req("--reason"), req("--at")),
            ),
            "pack-release": (
                "release a quarantined pack",
                lambda db, a: (
                    pack_maintenance.release_pack_quarantine(
                        db, c.actor_from(a), a.code, a.disposition, a.at, note=a.note or ""
                    ),
                    0,
                ),
                ("code", req("--disposition"), req("--at"), "--note"),
            ),
            "pack-expire": (
                "sweep packs past expiry",
                lambda db, a: _expire(db, a),
                (req("--as-of"),),
            ),
        },
    )


def _expire(db: Database, a: Args) -> Result:
    result = pack_maintenance.expire_packs(db, c.actor_from(a), a.as_of)
    expired = result["expired"]
    return result, 1 if isinstance(expired, int) and expired else 0


def _register_cycles_recalls(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "cycle-create": (
                "start a sterilisation cycle",
                _cycle_create,
                (
                    req("--code"),
                    req("--method"),
                    req("--steriliser"),
                    req("--started-at"),
                    req("--packs"),
                    int_arg("--capacity"),
                ),
            ),
            "cycle-complete": (
                "complete a sterilisation cycle",
                _cycle_complete,
                (
                    "code",
                    req("--finished-at"),
                    int_arg("--temperature"),
                    int_arg("--pressure"),
                    int_arg("--duration"),
                    req("--indicator"),
                    dft("--cost", "0"),
                    "--failure-reason",
                ),
            ),
            "cycle-list": (
                "list sterilisation cycles",
                lambda db, a: (sterilisation.list_cycles(db, a.status, a.method, a.limit), 0),
                ("--status", "--method", LIMIT),
            ),
            "cycle-show": (
                "show a cycle and its packs",
                lambda db, a: (
                    {
                        **sterilisation.get_cycle(db, a.code),
                        "packs": sterilisation.list_cycle_packs(db, a.code),
                    },
                    0,
                ),
                ("code",),
            ),
            "recall-create": (
                "open a pack recall over a scope",
                _recall_create,
                (
                    req("--code"),
                    req("--reason"),
                    req("--severity"),
                    req("--initiated-at"),
                    "--cycle",
                    "--pack-type",
                    "--customer",
                    "--sterilised-from",
                    "--sterilised-to",
                ),
            ),
            "recall-show": ("show a recall and its lines", _recall_show, ("code",)),
            "recall-disposition": (
                "decide one recalled pack",
                lambda db, a: (
                    pack_recall_decisions.record_recall_disposition(
                        db, c.actor_from(a), a.code, a.pack, a.disposition, a.at, note=a.note or ""
                    ),
                    0,
                ),
                ("code", req("--pack"), req("--disposition"), req("--at"), "--note"),
            ),
            "recall-close": (
                "close a fully decided recall",
                lambda db, a: (
                    pack_recall_decisions.close_recall(db, c.actor_from(a), a.code, a.at),
                    0,
                ),
                ("code", req("--at")),
            ),
        },
    )


def register(group: SubParsers) -> None:
    _register_packs(group)
    _register_cycles_recalls(group)
