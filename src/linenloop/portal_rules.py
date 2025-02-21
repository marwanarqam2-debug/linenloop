"""Self-service ordering rules: windows, cut-offs, quantity bounds.

A rule scopes to a customer, optionally narrowed to one site or
contract, and states when orders may be placed (weekdays, daily
window), the cut-off after which placement counts from the next
day for lead time, lead days to delivery, and min/max quantities
per line and per order with a pack multiple. Per-item rule lines
override the bounds and may override the contract par.

Rules are effective-dated. Two active rules for one scope may not
overlap -- refused at creation -- and resolution prefers the most
specific scope in force: contract over site over customer. There
is no default rule: ordering with none in force refuses, because
a silent default window is how orders arrive nobody can fulfil.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.portal_common import (
    audit,
    create_row,
    customer_row,
    effective_range,
    fetch_coded,
    insert_child_row,
    list_rows,
    ranges_overlap,
    require_pieces,
    resolve_contract,
    resolve_item,
    resolve_site,
    stamp,
)
from linenloop.records import check_transition, record_status_change

RULE_STATUSES = ("active", "retired")
_TRANSITIONS: dict[str, tuple[str, ...]] = {"active": ("retired",), "retired": ()}

_SELECT = (
    "SELECT x.*, cu.code AS customer_code, s.code AS site_code,"
    " c.code AS contract_code FROM portal_order_rules x"
    " JOIN customers cu ON cu.id = x.customer_id"
    " LEFT JOIN customer_sites s ON s.id = x.site_id"
    " LEFT JOIN contracts c ON c.id = x.contract_id"
)


@mutation
def add_rule(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    order_weekdays: str,
    window_start: str,
    window_end: str,
    cutoff_time: str,
    lead_days: int,
    min_total_pieces: int,
    max_total_pieces: int,
    min_line_qty: int,
    max_line_qty: int,
    effective_from: str,
    site_code: str = "",
    contract_code: str = "",
    pack_multiple: int = 1,
    effective_to: str = "",
) -> Row:
    code = v.require_code(code, "portal rule code")
    weekdays = v.format_weekdays(v.parse_weekdays(order_weekdays, "order weekdays"))
    start = v.require_time(window_start, "window start")
    end = v.require_time(window_end, "window end")
    cutoff = v.require_time(cutoff_time, "cut-off time")
    if end <= start:
        raise ValidationError("order window end must be after its start")
    if not start <= cutoff <= end:
        raise ValidationError("cut-off time must fall inside the order window")
    if type(lead_days) is not int:
        raise ValidationError("lead days must be a whole number")
    lead_days = v.require_int(lead_days, "lead days", 0, 60)
    min_total = require_pieces(min_total_pieces, "minimum total pieces", 1)
    max_total = require_pieces(max_total_pieces, "maximum total pieces", 1)
    min_line = require_pieces(min_line_qty, "minimum line quantity", 1)
    max_line = require_pieces(max_line_qty, "maximum line quantity", 1)
    pack = require_pieces(pack_multiple, "pack multiple", 1)
    if min_total > max_total:
        raise ValidationError("minimum total pieces exceeds maximum total pieces")
    if min_line > max_line:
        raise ValidationError("minimum line quantity exceeds maximum line quantity")
    if max_line > max_total:
        raise ValidationError("maximum line quantity exceeds maximum total pieces")
    if pack > max_line:
        raise ValidationError("pack multiple exceeds maximum line quantity")
    eff_from, eff_to = effective_range(effective_from, effective_to or None)
    customer = customer_row(db, customer_code)
    site_id = int(resolve_site(db, customer_code, site_code)["id"]) if site_code else None
    contract_id = None
    if contract_code:
        contract = resolve_contract(db, contract_code)
        if int(contract["customer_id"]) != int(customer["id"]):
            raise ConflictError(
                f"contract {contract_code} belongs to {contract['customer_code']},"
                f" not {customer_code}"
            )
        contract_site = contract["site_id"]
        if site_id is not None and contract_site is not None and int(contract_site) != site_id:
            raise ConflictError(
                f"contract {contract_code} serves site {contract['site_code']}, not {site_code}"
            )
        contract_id = int(contract["id"])
        if site_id is None and contract["site_id"] is not None:
            site_id = int(contract["site_id"])
    _refuse_overlap(db, int(customer["id"]), site_id, contract_id, eff_from, eff_to)
    values: dict[str, object] = {
        "code": code,
        "customer_id": int(customer["id"]),
        "site_id": site_id,
        "contract_id": contract_id,
        "order_weekdays": weekdays,
        "window_start": start,
        "window_end": end,
        "cutoff_time": cutoff,
        "lead_days": lead_days,
        "min_total_pieces": min_total,
        "max_total_pieces": max_total,
        "min_line_qty": min_line,
        "max_line_qty": max_line,
        "pack_multiple": pack,
        "effective_from": eff_from.isoformat(),
        "effective_to": eff_to.isoformat() if eff_to else None,
        "status": "active",
        "created_by": actor,
        "created_at": stamp(),
    }
    create_row(
        db,
        actor,
        "portal_order_rules",
        "portal_order_rule",
        "portal order rule",
        values,
        {"code": code, "customer": customer_code},
    )
    return get_rule(db, code)


def _refuse_overlap(
    db: Database,
    customer_id: int,
    site_id: int | None,
    contract_id: int | None,
    eff_from: date,
    eff_to: date | None,
) -> None:
    rows = db.query(
        "SELECT code, effective_from, effective_to FROM portal_order_rules"
        " WHERE customer_id = ? AND status = 'active'"
        " AND site_id IS ? AND contract_id IS ?",
        (customer_id, site_id, contract_id),
    )
    for row in rows:
        if ranges_overlap(eff_from, eff_to, str(row["effective_from"]), row["effective_to"]):
            raise ConflictError(
                f"ordering rule {row['code']} already covers this scope"
                f" from {row['effective_from']}; retire it or narrow the dates"
            )


def get_rule(db: Database, code: str) -> dict[str, object]:
    rule = fetch_coded(db, _SELECT, code, "portal order rule")
    lines = db.query(
        "SELECT i.code AS item_code, l.min_qty, l.max_qty, l.pack_multiple,"
        " l.par_override FROM portal_rule_lines l JOIN items i ON i.id = l.item_id"
        " WHERE l.rule_id = ? ORDER BY i.code",
        (rule["id"],),
    )
    return {**rule, "lines": lines}


def list_rules(
    db: Database,
    customer_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    if status is not None:
        status = v.require_choice(status, RULE_STATUSES, "status")
    return list_rows(db, _SELECT, "x.code", limit, ("cu.code", customer_code), ("x.status", status))


@mutation
def retire_rule(db: Database, actor: str, code: str) -> Row:
    rule = fetch_coded(db, _SELECT, code, "portal order rule")
    check_transition(str(rule["status"]), "retired", _TRANSITIONS, "portal order rule", code)
    record_status_change(
        db, actor, "portal_order_rules", "portal_order_rule", code, rule, "retired"
    )
    return fetch_coded(db, _SELECT, code, "portal order rule")


@mutation
def set_rule_line(
    db: Database,
    actor: str,
    rule_code: str,
    item_code: str,
    min_qty: int,
    max_qty: int,
    pack_multiple: int = 1,
    par_override: int | None = None,
) -> dict[str, object]:
    """Create or replace one item's bounds inside a rule."""
    rule = fetch_coded(db, _SELECT, rule_code, "portal order rule")
    if rule["status"] != "active":
        raise StateError(f"portal order rule {rule_code} is {rule['status']}")
    item = resolve_item(db, item_code)
    low = require_pieces(min_qty, "minimum quantity", 1)
    high = require_pieces(max_qty, "maximum quantity", 1)
    pack = require_pieces(pack_multiple, "pack multiple", 1)
    if low > high:
        raise ValidationError("minimum quantity exceeds maximum quantity")
    if high > int(rule["max_total_pieces"]):
        raise ValidationError("maximum quantity exceeds the rule maximum total pieces")
    if pack > high:
        raise ValidationError("pack multiple exceeds maximum quantity")
    par = None
    if par_override is not None:
        par = require_pieces(par_override, "par override", 0)
    existing = db.query_one(
        "SELECT id FROM portal_rule_lines WHERE rule_id = ? AND item_id = ?",
        (rule["id"], item["id"]),
    )
    if existing:
        db.execute(
            "UPDATE portal_rule_lines SET min_qty = ?, max_qty = ?,"
            " pack_multiple = ?, par_override = ? WHERE id = ?",
            (low, high, pack, par, existing["id"]),
        )
        line_id = int(existing["id"])
    else:
        line_id = insert_child_row(
            db,
            "portal_rule_lines",
            {
                "rule_id": int(rule["id"]),
                "item_id": int(item["id"]),
                "min_qty": low,
                "max_qty": high,
                "pack_multiple": pack,
                "par_override": par,
            },
        )
    audit(
        db,
        actor,
        "portal_order_rule.line",
        "portal_order_rule",
        int(rule["id"]),
        {"rule": rule_code, "item": item_code, "line_id": line_id},
    )
    return get_rule(db, rule_code)


def resolve_rule(
    db: Database,
    customer_id: int,
    site_id: int | None,
    contract_id: int,
    on: date,
) -> Row:
    """The rule in force for a scope on a date, most specific first."""
    rows = db.query(
        "SELECT * FROM portal_order_rules WHERE customer_id = ? AND status = 'active'"
        " AND effective_from <= ? AND (effective_to IS NULL OR effective_to >= ?)"
        " AND (contract_id IS NULL OR contract_id = ?)"
        " AND (site_id IS NULL OR site_id IS ?)",
        (customer_id, on.isoformat(), on.isoformat(), contract_id, site_id),
    )
    if not rows:
        raise StateError(
            f"no portal ordering rule in force on {on.isoformat()};"
            " self-service ordering is closed until one is set"
        )

    def specificity(row: Row) -> tuple[int, int, int]:
        return (
            1 if row["contract_id"] is not None else 0,
            1 if row["site_id"] is not None else 0,
            int(row["id"]),
        )

    return max(rows, key=specificity)


def line_bounds(db: Database, rule: Row, item_id: int) -> tuple[int, int, int, int | None]:
    """(min, max, pack, par_override) for an item under a rule."""
    line = db.query_one(
        "SELECT min_qty, max_qty, pack_multiple, par_override FROM portal_rule_lines"
        " WHERE rule_id = ? AND item_id = ?",
        (rule["id"], item_id),
    )
    if line:
        par = int(line["par_override"]) if line["par_override"] is not None else None
        return int(line["min_qty"]), int(line["max_qty"]), int(line["pack_multiple"]), par
    return (
        int(rule["min_line_qty"]),
        int(rule["max_line_qty"]),
        int(rule["pack_multiple"]),
        None,
    )
