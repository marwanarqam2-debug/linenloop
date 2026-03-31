"""Contract SLA evaluation and the breach lifecycle.

Evaluating an active contract compares the producer's latest
delivery moment and row counts against the promised freshness
(hours) and completeness (basis points). The evaluation itself
is ledgered as a check row -- pass or breach, with the observed
values -- and each failed term opens a breach row the consumer
acknowledges and a second person resolves. Freshness is whole
hours between the two explicit moments; completeness is exact
basis points, capped at 10000 so over-delivery reads as whole
rather than as a number no SLA term can express. Nothing reads
the clock: both moments are arguments.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    require_second_person,
)
from linenloop.warehouse_common import (
    insert_child_row,
    ratio_bps,
    require_count,
    stamp,
)
from linenloop.warehouse_contracts import get_contract

BREACH_KINDS = ("freshness", "completeness", "compatibility")
BREACH_STATUSES = ("open", "acknowledged", "resolved")
_BREACH_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("acknowledged", "resolved"),
    "acknowledged": ("resolved",),
    "resolved": (),
}
_BREACH_SELECT = (
    "SELECT x.*, c.code AS contract_code, c.producer AS producer,"
    " c.consumer AS consumer FROM warehouse_breaches x"
    " JOIN warehouse_contracts c ON c.id = x.contract_id"
)


def open_breach(
    db: Database,
    actor: str,
    contract_id: int,
    check_id: int | None,
    kind: str,
    observed: int,
    threshold: int,
    detail: str,
    detected_on: str,
) -> Row:
    """Open one breach with a derived sequential code (``BR-<n>``)."""
    count = db.query_one("SELECT COUNT(*) AS n FROM warehouse_breaches")
    code = f"BR-{(int(count['n']) if count else 0) + 1}"
    create_coded(
        db,
        actor,
        "warehouse_breaches",
        "warehouse_breach",
        "contract breach",
        {
            "code": code,
            "contract_id": contract_id,
            "check_id": check_id,
            "kind": kind,
            "observed_value": observed,
            "threshold_value": threshold,
            "detail": detail,
            "detected_on": detected_on,
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "kind": kind, "observed": observed, "threshold": threshold},
    )
    return get_breach(db, code)


@mutation
def evaluate_contract(
    db: Database,
    actor: str,
    contract_code: str,
    checked_at: str,
    last_delivery_at: str,
    rows_expected: int,
    rows_received: int,
) -> Row:
    """Evaluate freshness and completeness; ledger check and breaches."""
    contract = get_contract(db, contract_code)
    if contract["status"] != "active":
        raise StateError(
            f"data contract {contract_code} is {contract['status']};"
            " only an active contract is evaluated"
        )
    checked = v.parse_moment(checked_at, "checked at")
    delivered = v.parse_moment(last_delivery_at, "last delivery at")
    if delivered > checked:
        raise ValidationError("last delivery is after the evaluation moment")
    expected = require_count(rows_expected, "rows expected", 1, 10**12)
    received = require_count(rows_received, "rows received", 0, 10**12)
    freshness_hours = int((checked - delivered).total_seconds()) // 3600
    completeness_bps = min(10000, ratio_bps(received, expected))
    published = db.query_one(
        "SELECT id FROM warehouse_contract_versions"
        " WHERE contract_id = ? AND status = 'published'"
        " ORDER BY major DESC, minor DESC LIMIT 1",
        (contract["id"],),
    )
    failures: list[tuple[str, int, int, str]] = []
    if freshness_hours > int(contract["freshness_sla_hours"]):
        failures.append(
            (
                "freshness",
                freshness_hours,
                int(contract["freshness_sla_hours"]),
                f"data is {freshness_hours}h old against a {contract['freshness_sla_hours']}h SLA",
            )
        )
    if completeness_bps < int(contract["completeness_min_bps"]):
        failures.append(
            (
                "completeness",
                completeness_bps,
                int(contract["completeness_min_bps"]),
                f"completeness {completeness_bps} bps against a"
                f" {contract['completeness_min_bps']} bps floor"
                f" ({received} of {expected} rows)",
            )
        )
    verdict = "breach" if failures else "pass"
    check_id = insert_child_row(
        db,
        "warehouse_contract_checks",
        {
            "contract_id": int(contract["id"]),
            "version_id": int(published["id"]) if published else None,
            "checked_at": v.moment_text(checked),
            "last_delivery_at": v.moment_text(delivered),
            "freshness_hours": freshness_hours,
            "rows_expected": expected,
            "rows_received": received,
            "completeness_bps": completeness_bps,
            "verdict": verdict,
            "breach_count": len(failures),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    breaches = [
        open_breach(
            db,
            actor,
            int(contract["id"]),
            check_id,
            kind,
            observed,
            threshold,
            detail,
            checked.date().isoformat(),
        )
        for kind, observed, threshold, detail in failures
    ]
    audit_row(
        db,
        actor,
        "warehouse_contract.evaluate",
        "warehouse_contract",
        int(contract["id"]),
        {"code": contract_code, "verdict": verdict, "breaches": len(breaches)},
    )
    return {
        "contract_code": contract_code,
        "checked_at": v.moment_text(checked),
        "freshness_hours": freshness_hours,
        "freshness_sla_hours": int(contract["freshness_sla_hours"]),
        "completeness_bps": completeness_bps,
        "completeness_min_bps": int(contract["completeness_min_bps"]),
        "rows_expected": expected,
        "rows_received": received,
        "verdict": verdict,
        "breach_count": len(breaches),
        "breaches": [{"code": breach["code"], "kind": breach["kind"]} for breach in breaches],
    }


def list_checks(db: Database, contract_code: str, limit: int = 500) -> list[Row]:
    """SLA check history for one contract, newest last."""
    v.require_int(limit, "limit", 1, 10000)
    contract = get_contract(db, contract_code)
    return db.query(
        "SELECT * FROM warehouse_contract_checks WHERE contract_id = ? ORDER BY id LIMIT ?",
        (contract["id"], limit),
    )


def get_breach(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _BREACH_SELECT, code, "contract breach")


def list_breaches(
    db: Database,
    status: str | None = None,
    contract_code: str | None = None,
    kind: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, BREACH_STATUSES)
    kind_cleaned = v.require_choice(kind, BREACH_KINDS, "breach kind") if kind else None
    return list_select(
        db,
        _BREACH_SELECT,
        "x.id",
        limit,
        ("x.status", cleaned),
        ("c.code", contract_code or None),
        ("x.kind", kind_cleaned),
    )


@mutation
def move_breach(db: Database, actor: str, code: str, status: str, on: str = "") -> Row:
    """Acknowledge a breach, or resolve it (second person, dated)."""
    breach = get_breach(db, code)
    target = status.strip().lower()
    extra: dict[str, object] = {}
    if target == "acknowledged":
        extra = {"acknowledged_by": actor}
    elif target == "resolved":
        require_second_person(actor, str(breach["created_by"]), f"resolving breach {code}")
        if not on:
            raise ValidationError("resolving a breach needs an --on date")
        day = v.parse_date(on, "resolved on")
        if day.isoformat() < str(breach["detected_on"]):
            raise ValidationError("a breach cannot resolve before it was detected")
        extra = {"resolved_by": actor, "resolved_on": day.isoformat()}
    move_status(
        db,
        actor,
        "warehouse_breaches",
        "warehouse_breach",
        "contract breach",
        breach,
        status,
        _BREACH_TRANSITIONS,
        extra=extra,
    )
    return get_breach(db, code)
