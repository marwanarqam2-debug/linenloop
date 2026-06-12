"""Health-score weight configs: components, defaults, stored weights.

Split out of :mod:`linenloop.health_scores` (round CA). Weights are
basis points summing to 10000, either the built-in default or a stored
config, so re-weighting health is a recorded decision rather than a
code edit nobody can date. This module owns that decision record;
health_scores owns scoring a customer against it and re-exports the
public names here, so existing import paths are unchanged.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError, ValidationError
from linenloop.records import ensure_new_code, fetch_by_code, insert_coded, list_coded

__all__ = [
    "COMPONENTS",
    "CONFIG_STATUSES",
    "DEFAULT_WEIGHTS",
    "add_config",
    "get_config",
    "list_configs",
    "retire_config",
    "weights_for",
]

COMPONENTS = ("otif", "complaints", "payment", "usage", "engagement")
DEFAULT_WEIGHTS: dict[str, int] = {
    "otif": 3000,
    "complaints": 2000,
    "payment": 2000,
    "usage": 1500,
    "engagement": 1500,
}
CONFIG_STATUSES = ("active", "retired")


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
    insert_coded(
        db,
        actor,
        "health_score_configs",
        "health_score_config",
        {
            "code": code,
            "name": v.require_text(name, "name"),
            "otif_weight_bps": otif_weight_bps,
            "complaints_weight_bps": complaints_weight_bps,
            "payment_weight_bps": payment_weight_bps,
            "usage_weight_bps": usage_weight_bps,
            "engagement_weight_bps": engagement_weight_bps,
            "actor": actor,
            "created_at": utc_now(),
        },
        {"code": code, "weights": weights},
        action="health.config_add",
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
