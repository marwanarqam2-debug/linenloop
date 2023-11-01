"""Config document shape: structural validation and canonical form.

Split from :mod:`linenloop.config_as_code`. Structural problems --
unknown keys, wrong types, duplicate identities, oversized lists,
float money -- refuse the document here, before any diffing.
Semantic disagreements with current state are the diff's business
(:mod:`linenloop.config_diff`) and become conflict items there.
"""

from __future__ import annotations

from typing import Any

from linenloop import validation as v
from linenloop.errors import ValidationError
from linenloop.platform_common import check_keys
from linenloop.tenancy_flags import FLAG_STATUSES, OVERRIDE_STATES

CONFIG_FORMAT = "linenloop-config"
CONFIG_VERSION = 1
CARD_STATUSES = ("draft", "active", "retired")
_DOCUMENT_KEYS = ("format", "version", "tenant", "prune", "config", "flags", "rate_cards")


def _bool_field(entry: dict[str, Any], key: str, field: str) -> bool:
    value = entry.get(key)
    if not isinstance(value, bool):
        raise ValidationError(f"{field} {key} must be true or false")
    return value


def _validate_config_entries(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or len(raw) > 500:
        raise ValidationError("config must be a list of at most 500 entries")
    entries: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for entry in raw:
        if not isinstance(entry, dict):
            raise ValidationError("each config entry must be a JSON object")
        check_keys(entry, ("key", "scope", "value"), "config entry")
        key, scope, value = entry.get("key"), entry.get("scope"), entry.get("value")
        if not isinstance(key, str) or not isinstance(scope, str) or not isinstance(value, str):
            raise ValidationError("config entry key, scope and value must be text")
        if scope != "global":
            scope = v.require_code(scope, "config scope tenant")
        if (scope, key) in seen:
            raise ValidationError(f"config names {key} for scope {scope} twice")
        seen.add((scope, key))
        entries.append({"key": key, "scope": scope, "value": value})
    return sorted(entries, key=lambda e: (e["key"], e["scope"]))


def _validate_flags(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or len(raw) > 500:
        raise ValidationError("flags must be a list of at most 500 entries")
    flags: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in raw:
        if not isinstance(entry, dict):
            raise ValidationError("each flag entry must be a JSON object")
        check_keys(
            entry,
            (
                "code",
                "name",
                "description",
                "base_enabled",
                "rollout_percent",
                "status",
                "overrides",
            ),
            "flag entry",
        )
        code = v.require_code(str(entry.get("code", "")), "flag code")
        if code in seen:
            raise ValidationError(f"flags name {code} twice")
        seen.add(code)
        rollout = entry.get("rollout_percent")
        if not isinstance(rollout, int) or isinstance(rollout, bool):
            raise ValidationError(f"flag {code} rollout_percent must be a whole number")
        v.require_int(rollout, "rollout percent", 0, 100)
        overrides_raw = entry.get("overrides", {})
        if not isinstance(overrides_raw, dict) or len(overrides_raw) > 500:
            raise ValidationError(f"flag {code} overrides must be an object")
        overrides = {
            v.require_code(tenant, "override tenant"): v.require_choice(
                str(state), OVERRIDE_STATES, "override state"
            )
            for tenant, state in overrides_raw.items()
        }
        flags.append(
            {
                "code": code,
                "name": v.require_text(str(entry.get("name", "")), "flag name"),
                "description": v.optional_text(
                    str(entry.get("description", "")), "flag description"
                ),
                "base_enabled": _bool_field(entry, "base_enabled", f"flag {code}"),
                "rollout_percent": rollout,
                "status": v.require_choice(
                    str(entry.get("status", "")), FLAG_STATUSES, "flag status"
                ),
                "overrides": dict(sorted(overrides.items())),
            }
        )
    return sorted(flags, key=lambda flag: flag["code"])


def _validate_cards(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or len(raw) > 500:
        raise ValidationError("rate_cards must be a list of at most 500 entries")
    cards: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in raw:
        if not isinstance(entry, dict):
            raise ValidationError("each rate card entry must be a JSON object")
        check_keys(entry, ("code", "name", "status", "lines"), "rate card entry")
        code = v.require_code(str(entry.get("code", "")), "rate card code")
        if code in seen:
            raise ValidationError(f"rate_cards name {code} twice")
        seen.add(code)
        lines_raw = entry.get("lines", [])
        if not isinstance(lines_raw, list) or len(lines_raw) > 1000:
            raise ValidationError(f"rate card {code} lines must be a list of ≤1000")
        lines: list[dict[str, Any]] = []
        line_keys: set[tuple[str, int]] = set()
        for line in lines_raw:
            if not isinstance(line, dict):
                raise ValidationError(f"rate card {code} line must be a JSON object")
            check_keys(line, ("item", "min_quantity", "rental_cents"), "rate card line")
            item = v.require_code(str(line.get("item", "")), "item code")
            quantity, cents = line.get("min_quantity"), line.get("rental_cents")
            if not isinstance(quantity, int) or isinstance(quantity, bool):
                raise ValidationError(f"rate card {code} min_quantity must be whole")
            if not isinstance(cents, int) or isinstance(cents, bool):
                raise ValidationError(f"rate card {code} rental_cents must be integer cents")
            v.require_int(quantity, "minimum quantity", 1, 1000000)
            v.require_int(cents, "rental price", minimum=0)
            if (item, quantity) in line_keys:
                raise ValidationError(f"rate card {code} prices {item}@{quantity} twice")
            line_keys.add((item, quantity))
            lines.append({"item": item, "min_quantity": quantity, "rental_cents": cents})
        cards.append(
            {
                "code": code,
                "name": v.require_text(str(entry.get("name", "")), "rate card name"),
                "status": v.require_choice(
                    str(entry.get("status", "")), CARD_STATUSES, "rate card status"
                ),
                "lines": sorted(lines, key=lambda line: (line["item"], line["min_quantity"])),
            }
        )
    return sorted(cards, key=lambda card: card["code"])


def validate_config_document(document: Any) -> dict[str, Any]:
    """Structural validation; returns the canonical document."""
    if not isinstance(document, dict):
        raise ValidationError("config document must be a JSON object")
    check_keys(document, _DOCUMENT_KEYS, "config document")
    if document.get("format") != CONFIG_FORMAT:
        raise ValidationError(f"config format must be {CONFIG_FORMAT!r}")
    if document.get("version") != CONFIG_VERSION:
        raise ValidationError(f"config version must be {CONFIG_VERSION}")
    tenant = document.get("tenant")
    if tenant is not None:
        tenant = v.require_code(str(tenant), "tenant code")
    prune = document.get("prune", False)
    if not isinstance(prune, bool):
        raise ValidationError("config prune must be true or false")
    return {
        "format": CONFIG_FORMAT,
        "version": CONFIG_VERSION,
        "tenant": tenant,
        "prune": prune,
        "config": _validate_config_entries(document.get("config", [])),
        "flags": _validate_flags(document.get("flags", [])),
        "rate_cards": _validate_cards(document.get("rate_cards", [])),
    }
