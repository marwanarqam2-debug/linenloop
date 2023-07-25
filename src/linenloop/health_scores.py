"""Contract health scores: named, weighted, explainable components.

Five components, each 0-100 from records the business already keeps:
OTIF (service_levels.measure_otif), complaints (cases by severity),
payment (credit behaviour), usage (deliveries completed and pieces
filled against plan) and engagement (primary contacts in place,
documents and QBR packs shared, reference visits hosted). Weights
are basis points summing to 10000, either the built-in default or a
stored config, so re-weighting health is a recorded decision rather
than a code edit nobody can date.

A component with no data (no deliveries in the period, say) is
excluded and the remaining weights renormalise; it is never scored
as zero or a hundred, because "we did not deliver" is not the same
fact as "we delivered badly". The explain output names every
component's raw score, weight, contribution and the facts behind it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, cast

from linenloop import validation as v
from linenloop.credit import behaviour
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError, ValidationError
from linenloop.records import ensure_new_code, fetch_by_code, list_coded
from linenloop.service_levels import measure_otif
from linenloop.success_common import clamp_score, health_band, resolve_scope

COMPONENTS = ("otif", "complaints", "payment", "usage", "engagement")
DEFAULT_WEIGHTS: dict[str, int] = {
    "otif": 3000,
    "complaints": 2000,
    "payment": 2000,
    "usage": 1500,
    "engagement": 1500,
}
CONFIG_STATUSES = ("active", "retired")


@dataclass(frozen=True)
class HealthScore:
    score: int
    band: str
    components: dict[str, dict[str, Any]]


def score_components(raw: dict[str, int | None], weights: dict[str, int]) -> HealthScore:
    """Pure weighted scoring; ``None`` components are excluded, named."""
    _validate_weights(weights)
    included = {name: raw[name] for name in COMPONENTS if raw.get(name) is not None}
    if not included:
        raise StateError("no health component has data in this period")
    total_weight = sum(weights[name] for name in included)
    components: dict[str, dict[str, Any]] = {}
    points = 0.0
    for name in COMPONENTS:
        value = raw.get(name)
        if value is None:
            components[name] = {
                "score": None,
                "weight_bps": weights[name],
                "effective_weight_bps": 0,
                "contribution": 0.0,
                "excluded": "no data in period",
            }
            continue
        effective = round(10000 * weights[name] / total_weight)
        contribution = value * weights[name] / total_weight
        points += contribution
        components[name] = {
            "score": value,
            "weight_bps": weights[name],
            "effective_weight_bps": effective,
            "contribution": round(contribution, 2),
            "excluded": "",
        }
    score = clamp_score(points)
    return HealthScore(score, health_band(score), components)


def _validate_weights(weights: dict[str, int]) -> None:
    if set(weights) != set(COMPONENTS):
        raise ValidationError(f"weights must name exactly: {', '.join(COMPONENTS)}")
    for name, weight in weights.items():
        v.require_int(weight, f"{name} weight bps", 0, 10000)
    if sum(weights.values()) != 10000:
        raise ValidationError(f"health weights must sum to 10000 bps, got {sum(weights.values())}")


@mutation
def add_config(
    db: Database,
    actor: str,
    code: str,
    name: str,
    otif_weight_bps: int,
    complaints_weight_bps: int,
    payment_weight_bps: int,
    usage_weight_bps: int,
    engagement_weight_bps: int,
) -> Row:
    code = v.require_code(code, "config code")
    ensure_new_code(db, "health_score_configs", code, "health score config")
    weights = {
        "otif": otif_weight_bps,
        "complaints": complaints_weight_bps,
        "payment": payment_weight_bps,
        "usage": usage_weight_bps,
        "engagement": engagement_weight_bps,
    }
    _validate_weights(weights)
    cursor = db.execute(
        "INSERT INTO health_score_configs"
        " (code, name, otif_weight_bps, complaints_weight_bps, payment_weight_bps,"
        "  usage_weight_bps, engagement_weight_bps, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            v.require_text(name, "name"),
            otif_weight_bps,
            complaints_weight_bps,
            payment_weight_bps,
            usage_weight_bps,
            engagement_weight_bps,
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "health.config_add",
        "health_score_config",
        int(cursor.lastrowid or 0),
        {"code": code, "weights": weights},
    )
    return get_config(db, code)


def get_config(db: Database, code: str) -> Row:
    row = fetch_by_code(
        db,
        "SELECT * FROM health_score_configs WHERE code = ?",
        code,
        "health score config",
        "config code",
    )
    row["weights"] = _weights_of(row)
    return row


def list_configs(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    status = v.check_listing(limit, status, CONFIG_STATUSES)
    rows = list_coded(db, "health_score_configs", limit, ("status", status))
    for row in rows:
        row["weights"] = _weights_of(row)
    return rows


@mutation
def retire_config(db: Database, actor: str, code: str) -> Row:
    config = get_config(db, code)
    if config["status"] == "retired":
        raise StateError(f"health score config {code} is already retired")
    db.execute("UPDATE health_score_configs SET status = 'retired' WHERE id = ?", (config["id"],))
    db.audit(
        actor, "health.config_retire", "health_score_config", int(config["id"]), {"code": code}
    )
    return get_config(db, code)


def _weights_of(row: Row) -> dict[str, int]:
    return {name: int(row[f"{name}_weight_bps"]) for name in COMPONENTS}


def weights_for(db: Database, config_code: str | None) -> tuple[str, dict[str, int]]:
    if not config_code:
        return "", dict(DEFAULT_WEIGHTS)
    config = get_config(db, config_code)
    if config["status"] != "active":
        raise StateError(f"health score config {config_code} is {config['status']}")
    return config_code, _weights_of(config)


def _complaint_facts(db: Database, customer_id: int, start: date, end: date) -> Row:
    row = db.query_one(
        "SELECT COUNT(*) AS cases,"
        " SUM(CASE WHEN severity = 'critical' THEN 1 ELSE 0 END) AS critical,"
        " SUM(CASE WHEN severity = 'major' THEN 1 ELSE 0 END) AS major,"
        " SUM(CASE WHEN severity = 'minor' THEN 1 ELSE 0 END) AS minor,"
        " SUM(CASE WHEN status IN ('open', 'investigating', 'waiting_customer')"
        "      THEN 1 ELSE 0 END) AS still_open"
        " FROM cases WHERE customer_id = ? AND substr(opened_at, 1, 10) BETWEEN ? AND ?",
        (customer_id, start.isoformat(), end.isoformat()),
    )
    return {key: int(row[key] or 0) for key in row} if row else {}


def _usage_facts(
    db: Database, customer_id: int, contract_id: int | None, start: date, end: date
) -> Row:
    row = db.query_one(
        "SELECT COUNT(*) AS scheduled,"
        " SUM(CASE WHEN d.status = 'delivered' THEN 1 ELSE 0 END) AS delivered,"
        " SUM(CASE WHEN d.status = 'cancelled' THEN 1 ELSE 0 END) AS cancelled"
        " FROM deliveries d JOIN contracts c ON c.id = d.contract_id"
        " WHERE c.customer_id = ? AND (? IS NULL OR d.contract_id = ?)"
        " AND d.scheduled_on BETWEEN ? AND ?",
        (customer_id, contract_id, contract_id, start.isoformat(), end.isoformat()),
    )
    return {key: int(row[key] or 0) for key in row} if row else {}


def _engagement_facts(db: Database, customer_id: int, start: date, end: date) -> Row:
    row = db.query_one(
        "SELECT"
        " (SELECT COUNT(DISTINCT role) FROM contacts WHERE customer_id = ?"
        "   AND status = 'active' AND is_primary = 1) AS primary_roles,"
        " (SELECT COUNT(*) FROM contacts WHERE customer_id = ? AND status = 'active')"
        "   AS active_contacts,"
        " (SELECT COUNT(*) FROM generated_documents WHERE customer_id = ?"
        "   AND substr(created_at, 1, 10) BETWEEN ? AND ?) AS documents,"
        " (SELECT COUNT(*) FROM qbr_packs WHERE customer_id = ?"
        "   AND period_end BETWEEN ? AND ?) AS qbr_packs,"
        " (SELECT COUNT(*) FROM reference_visits rv"
        "   JOIN reference_customers rc ON rc.id = rv.reference_id"
        "   WHERE rc.customer_id = ? AND rv.status = 'completed'"
        "   AND rv.completed_on BETWEEN ? AND ?) AS reference_visits",
        (
            customer_id,
            customer_id,
            customer_id,
            start.isoformat(),
            end.isoformat(),
            customer_id,
            start.isoformat(),
            end.isoformat(),
            customer_id,
            start.isoformat(),
            end.isoformat(),
        ),
    )
    return {key: int(row[key] or 0) for key in row} if row else {}


def compute_health(
    db: Database,
    customer_code: str,
    period_start: str,
    period_end: str,
    contract_code: str | None = None,
    config_code: str | None = None,
) -> dict[str, Any]:
    """Live health score with every component's facts; stores nothing."""
    start, end = v.parse_period(period_start, period_end)
    customer, contract = resolve_scope(db, customer_code, contract_code)
    used_config, weights = weights_for(db, config_code)
    otif = measure_otif(db, start.isoformat(), end.isoformat(), customer_code, contract_code)
    complaints = _complaint_facts(db, int(customer["id"]), start, end)
    usage = _usage_facts(
        db, int(customer["id"]), int(contract["id"]) if contract else None, start, end
    )
    engagement = _engagement_facts(db, int(customer["id"]), start, end)
    payment = behaviour(db, customer_code)

    raw: dict[str, int | None] = {}
    otif_bps = cast("int | None", otif["otif_bps"])
    raw["otif"] = clamp_score(otif_bps / 100) if otif_bps is not None else None
    # Complaints: a critical case costs 25, major 12, minor 4, and a
    # case still open at period end costs 5 more -- unresolved pain
    # is worse than pain that was fixed.
    penalty = (
        25 * complaints["critical"]
        + 12 * complaints["major"]
        + 4 * complaints["minor"]
        + 5 * complaints["still_open"]
    )
    raw["complaints"] = clamp_score(100 - penalty)
    # Payment: punctuality against terms plus overdue share, mirroring
    # the credit score's language so the two never contradict.
    raw["payment"] = clamp_score(
        100
        - min(60.0, max(0.0, float(payment["average_days_late"])) * 2)
        - min(40.0, float(payment["overdue_share_percent"]) * 0.4)
    )
    if usage["scheduled"]:
        completion = 100 * usage["delivered"] / usage["scheduled"]
        fill = cast("int | None", otif["fill_rate_bps"])
        raw["usage"] = clamp_score(
            0.6 * completion + 0.4 * (fill / 100 if fill is not None else completion)
        )
    else:
        raw["usage"] = None
    # Engagement: primary contacts are the floor (10 per role, four
    # roles), shared documents/QBRs and hosted visits are the rest.
    raw["engagement"] = clamp_score(
        10 * min(4, engagement["primary_roles"])
        + 5 * min(4, engagement["active_contacts"])
        + 10 * min(2, engagement["documents"])
        + 10 * min(1, engagement["qbr_packs"])
        + 10 * min(1, engagement["reference_visits"])
    )
    result = score_components(raw, weights)
    return {
        "customer_code": customer_code,
        "contract_code": contract_code,
        "config_code": used_config,
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "score": result.score,
        "band": result.band,
        "components": result.components,
        "facts": {
            "otif": otif,
            "complaints": complaints,
            "payment": payment,
            "usage": usage,
            "engagement": engagement,
        },
    }


def explain_health(
    db: Database,
    customer_code: str,
    period_start: str | None = None,
    period_end: str | None = None,
    contract_code: str | None = None,
    config_code: str | None = None,
) -> dict[str, Any]:
    """Compute (default: trailing 90 days) plus a plain-language read."""
    end = v.parse_date(period_end, "period end") if period_end else date.today()
    start = v.parse_date(period_start, "period start") if period_start else end - timedelta(days=89)
    result = compute_health(
        db, customer_code, start.isoformat(), end.isoformat(), contract_code, config_code
    )
    lines: list[str] = []
    components = cast("dict[str, dict[str, Any]]", result["components"])
    for name in COMPONENTS:
        entry = components[name]
        if entry["score"] is None:
            lines.append(f"{name}: no data in period, excluded and weights renormalised")
        else:
            lines.append(
                f"{name}: {entry['score']}/100 at {entry['effective_weight_bps'] / 100:.1f}%"
                f" weight contributes {entry['contribution']} points"
            )
    weakest = min(
        (name for name in COMPONENTS if components[name]["score"] is not None),
        key=lambda name: int(components[name]["score"]),
    )
    result["explanation"] = lines
    result["weakest_component"] = weakest
    result["summary"] = (
        f"{customer_code} health {result['score']}/100 ({result['band']})"
        f" for {result['period_start']} to {result['period_end']};"
        f" weakest component is {weakest}"
    )
    return result


def facts_json(result: dict[str, Any]) -> str:
    return json.dumps(result["facts"], sort_keys=True, default=str)
