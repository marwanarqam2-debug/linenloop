"""Declared configuration keys and typed value parsing.

Split from :mod:`linenloop.tenancy_config` at the declaration seam:
this module knows what settings exist and how their text forms parse,
but nothing about storage, scopes or history.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from linenloop import validation as v
from linenloop.errors import ValidationError
from linenloop.money import format_cents, parse_cents

VALUE_TYPES = ("bool", "int", "string", "choice", "money_cents", "percent_bps")
SCOPES = ("global", "tenant", "both")


@dataclass(frozen=True)
class ConfigKey:
    """One declared setting: type, default, scopes and bounds."""

    key: str
    value_type: str
    default: str
    scope: str
    description: str
    minimum: int | None = None
    maximum: int | None = None
    choices: tuple[str, ...] = ()
    max_length: int = 200


# Declared defaults are the behaviour of a database that has never
# been configured, so they must match the pre-tenancy hard-coded
# behaviour wherever one existed (payment terms, wash program).
CONFIG_KEYS: dict[str, ConfigKey] = {
    spec.key: spec
    for spec in (
        ConfigKey(
            "billing.payment_terms_days",
            "int",
            "30",
            "both",
            "Default payment terms in days for new invoices",
            0,
            365,
        ),
        ConfigKey(
            "billing.minimum_charge",
            "money_cents",
            "0",
            "both",
            "Minimum charge per delivery, as a decimal amount",
            0,
            100000000,
        ),
        ConfigKey(
            "billing.tax_rate_bps",
            "percent_bps",
            "0",
            "both",
            "Default tax rate in basis points",
            0,
            10000,
        ),
        ConfigKey(
            "deliveries.require_signature",
            "bool",
            "false",
            "both",
            "Require a signature record to complete a delivery",
        ),
        ConfigKey(
            "deliveries.max_stops_per_route",
            "int",
            "40",
            "both",
            "Planning ceiling for stops on one route",
            1,
            500,
        ),
        ConfigKey(
            "wash.default_program",
            "choice",
            "standard",
            "both",
            "Wash program used when a batch names none",
            choices=("standard", "whites_hot", "delicates", "heavy"),
        ),
        ConfigKey(
            "inventory.low_stock_threshold",
            "int",
            "10",
            "both",
            "Pieces at or below which a pool counts as low stock",
            0,
            100000,
        ),
        ConfigKey(
            "documents.footer_text",
            "string",
            "",
            "both",
            "Footer line printed on customer documents",
            max_length=300,
        ),
        ConfigKey(
            "notifications.from_name",
            "string",
            "Linenloop",
            "both",
            "Sender name on outbound notifications",
            max_length=80,
        ),
        ConfigKey(
            "security.session_timeout_minutes",
            "int",
            "480",
            "global",
            "Idle session timeout; global because tenants share one login surface",
            15,
            1440,
        ),
        ConfigKey(
            "tenancy.isolation_strict",
            "bool",
            "false",
            "tenant",
            "Refuse assignments that would cross this tenant's boundary",
        ),
        ConfigKey(
            "reporting.default_period_days",
            "int",
            "30",
            "both",
            "Look-back window for reports that name no period",
            1,
            366,
        ),
    )
}


def get_config_key(key: str) -> ConfigKey:
    spec = CONFIG_KEYS.get(key.strip())
    if spec is None:
        raise ValidationError(f"unknown config key: {key!r} (see tenant-config keys)")
    return spec


def list_config_keys(scope: str | None = None) -> list[dict[str, Any]]:
    if scope is not None:
        scope = v.require_choice(scope, ("global", "tenant"), "scope")
    rows: list[dict[str, Any]] = []
    for spec in CONFIG_KEYS.values():
        if scope is not None and spec.scope not in (scope, "both"):
            continue
        rows.append(
            {
                "key": spec.key,
                "type": spec.value_type,
                "default": spec.default,
                "scope": spec.scope,
                "description": spec.description,
                "minimum": spec.minimum,
                "maximum": spec.maximum,
                "choices": ",".join(spec.choices),
            }
        )
    return rows


def parse_config_value(spec: ConfigKey, text: str) -> str:
    """Validate operator text for a key; return canonical stored text."""
    cleaned = text.strip()
    if spec.value_type == "bool":
        lowered = cleaned.lower()
        if lowered in ("true", "yes", "1", "on"):
            return "true"
        if lowered in ("false", "no", "0", "off"):
            return "false"
        raise ValidationError(f"{spec.key} must be true or false: {text!r}")
    if spec.value_type == "string":
        if len(cleaned) > spec.max_length:
            raise ValidationError(f"{spec.key} must be at most {spec.max_length} characters")
        return cleaned
    if spec.value_type == "choice":
        return v.require_choice(cleaned, spec.choices, spec.key)
    if spec.value_type == "money_cents":
        cents = parse_cents(cleaned, spec.key)
        v.require_int(cents, spec.key, spec.minimum, spec.maximum)
        return str(cents)
    # int and percent_bps share integer parsing; the type name is what
    # tells a reader (and the formatter) how to interpret the number.
    try:
        number = int(cleaned, 10)
    except ValueError:
        raise ValidationError(f"{spec.key} must be a whole number: {text!r}") from None
    v.require_int(number, spec.key, spec.minimum, spec.maximum)
    return str(number)


def decode_config_value(spec: ConfigKey, stored: str) -> Any:
    """Typed Python value for canonical stored text."""
    if spec.value_type == "bool":
        return stored == "true"
    if spec.value_type in ("int", "money_cents", "percent_bps"):
        return int(stored)
    return stored


def display_config_value(spec: ConfigKey, stored: str) -> str:
    """Human spelling: money as a decimal amount, percent with units."""
    if spec.value_type == "money_cents":
        return format_cents(int(stored))
    if spec.value_type == "percent_bps":
        return f"{int(stored) / 100:.2f}%"
    return stored
