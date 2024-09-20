"""Healthcare outbreak leaves: outbreaks and stock quarantine."""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import outbreak_clearance, outbreak_response, outbreak_stock, outbreaks
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.errors import ValidationError
from linenloop.money import parse_cents

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft, flg = c.required, c.integer, c.defaulted, c.flag
LIMIT = c.LIMIT_ARG


def _outbreak_declare(db: Database, a: Args) -> Result:
    return outbreaks.declare_outbreak(
        db,
        c.actor_from(a),
        a.code,
        a.customer,
        a.ward_type,
        a.pathogen,
        a.severity,
        a.declared_at,
        site_code=a.site,
        organism=a.organism or "",
        incident_code=a.incident,
        enhanced_protocol_code=a.enhanced_protocol,
        min_clearance_days=a.min_clearance_days,
        required_clearance_checks=a.required_checks,
    ), 0


def _outbreak_advance(db: Database, a: Args) -> Result:
    """Contain, clear or close: one leaf, three guarded transitions."""
    actor = c.actor_from(a)
    if a.to == "contained":
        return outbreak_response.contain_outbreak(db, actor, a.code, a.at), 0
    if a.to == "cleared":
        if not a.note:
            raise ValidationError("clearing needs --note with the clearance note")
        return outbreak_clearance.clear_outbreak(db, actor, a.code, a.at, a.note), 0
    if a.to == "closed":
        if not a.note:
            raise ValidationError("closing needs --note with the close summary")
        return outbreak_clearance.close_outbreak(db, actor, a.code, a.at, a.note), 0
    raise ValidationError(f"--to must be contained, cleared or closed: {a.to!r}")


def _outbreak_show(db: Database, a: Args) -> Result:
    row = outbreaks.get_outbreak(db, a.code)
    actions = outbreaks.list_outbreak_actions(db, a.code)
    return {**row, "actions": actions}, 1 if int(row["pending_actions"]) else 0


def _outbreak_list(db: Database, a: Args) -> Result:
    rows = outbreaks.list_outbreaks(db, a.customer, a.status, a.severity, a.limit)
    open_rows = [row for row in rows if row["status"] in ("declared", "contained")]
    return rows, 1 if open_rows else 0


_quarantine_create = c.call_handler(
    outbreak_stock.quarantine_stock,
    "code",
    "item",
    "customer",
    "quantity",
    "source",
    "reason",
    "at",
    actor=True,
    kw={"site_code": "site", "outbreak_code": "outbreak"},
)


def _quarantine_list(db: Database, a: Args) -> Result:
    rows = outbreak_stock.list_quarantines(db, a.status, a.customer, a.outbreak, a.limit)
    held = [row for row in rows if row["status"] == "quarantined"]
    return rows, 1 if held else 0


def _register_outbreaks(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "outbreak-declare": (
                "declare an outbreak and its checklist",
                _outbreak_declare,
                c.spec(
                    "code! customer! site ward-type! pathogen! severity! declared-at!",
                    "organism incident enhanced-protocol min-clearance-days:int=7",
                    "required-checks:int=2",
                ),
            ),
            "outbreak-list": (
                "list outbreaks",
                _outbreak_list,
                c.spec("customer status severity @limit"),
            ),
            "outbreak-show": ("show an outbreak and its actions", _outbreak_show, c.spec("=code")),
            "outbreak-action": (
                "complete or waive a response action",
                lambda db, a: (
                    outbreak_response.decide_outbreak_action(
                        db,
                        c.actor_from(a),
                        a.code,
                        a.kind,
                        a.decision,
                        a.at,
                        note=a.note or "",
                        cost_cents=parse_cents(a.cost, "cost"),
                    ),
                    0,
                ),
                (
                    "code",
                    req("--kind"),
                    req("--decision"),
                    req("--at"),
                    "--note",
                    dft("--cost", "0"),
                ),
            ),
            "outbreak-advance": (
                "contain, clear or close an outbreak",
                _outbreak_advance,
                c.spec("=code to! at! note"),
            ),
        },
    )


def _register_quarantine(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "quarantine-create": (
                "hold pooled stock out of circulation",
                _quarantine_create,
                c.spec("code! item! customer! site quantity:int! source! reason! at!", "outbreak"),
            ),
            "quarantine-list": (
                "list stock quarantines",
                _quarantine_list,
                c.spec("status customer outbreak @limit"),
            ),
            "quarantine-decide": (
                "release, destroy or reprocess held stock",
                lambda db, a: (
                    outbreak_stock.decide_quarantine(
                        db, c.actor_from(a), a.code, a.disposition, a.at, note=a.note or ""
                    ),
                    0,
                ),
                c.spec("=code disposition! at! note"),
            ),
        },
    )


def register(group: SubParsers) -> None:
    _register_outbreaks(group)
    _register_quarantine(group)
