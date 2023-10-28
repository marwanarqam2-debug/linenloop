"""Diffing a config document against current state.

Split from :mod:`linenloop.config_as_code`: that module owns the
document shape and the persisted plan; this one owns the per-section
comparison rules, including which disagreements are updates and
which are conflicts an operator must resolve by declaring something
new (a retired flag, an active card's lines, an identity field).
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.errors import ValidationError
from linenloop.platform_common import canonical_json
from linenloop.tenancy import get_tenant
from linenloop.tenancy_config_keys import get_config_key, parse_config_value


def _item(
    section: str, key: str, action: str, before: Any, after: Any, reason: str = ""
) -> dict[str, Any]:
    return {
        "section": section,
        "entity_key": key,
        "action": action,
        "before_value": "" if before is None else canonical_json(before),
        "after_value": "" if after is None else canonical_json(after),
        "reason": reason,
    }


def _diff_config(
    db: Database, desired: dict[str, Any], current: dict[str, Any]
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    current_map = {(e["scope"], e["key"]): e for e in current["config"]}
    desired_keys: set[tuple[str, str]] = set()
    for entry in desired["config"]:
        identity = (entry["scope"], entry["key"])
        desired_keys.add(identity)
        key = f"{entry['scope']}/{entry['key']}"
        before = current_map.get(identity)
        try:
            spec = get_config_key(entry["key"])
            canonical = parse_config_value(spec, entry["value"])
            if entry["scope"] == "global" and spec.scope == "tenant":
                raise ValidationError(f"{entry['key']} is tenant-scoped")
            if entry["scope"] != "global" and spec.scope == "global":
                raise ValidationError(f"{entry['key']} is global-only")
            if entry["scope"] != "global":
                get_tenant(db, entry["scope"])
        except ValidationError as exc:
            items.append(_item("config", key, "conflict", before, entry, exc.message))
            continue
        normalised = {**entry, "value": canonical}
        if before is None:
            items.append(_item("config", key, "create", None, normalised))
        elif before["value"] != canonical:
            items.append(_item("config", key, "update", before, normalised))
        else:
            items.append(_item("config", key, "noop", before, normalised))
    if desired["prune"]:
        for identity, before in sorted(current_map.items()):
            if identity not in desired_keys:
                key = f"{identity[0]}/{identity[1]}"
                items.append(_item("config", key, "delete", before, None, "prune"))
    return items


def _diff_flags(
    db: Database, desired: dict[str, Any], current: dict[str, Any]
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    current_map = {flag["code"]: flag for flag in current["flags"]}
    desired_codes: set[str] = set()
    for flag in desired["flags"]:
        code = flag["code"]
        desired_codes.add(code)
        before = current_map.get(code)
        core = {
            k: flag[k]
            for k in ("code", "name", "description", "base_enabled", "rollout_percent", "status")
        }
        if before is None:
            items.append(_item("flags", code, "create", None, core))
        else:
            before_core = {k: before[k] for k in core}
            if before["status"] == "retired" and flag["status"] != "retired":
                items.append(
                    _item(
                        "flags",
                        code,
                        "conflict",
                        before_core,
                        core,
                        "a retired flag cannot return; declare a new flag",
                    )
                )
            elif (before["name"], before["description"]) != (flag["name"], flag["description"]):
                items.append(
                    _item(
                        "flags",
                        code,
                        "conflict",
                        before_core,
                        core,
                        "flag name/description are identity, not config",
                    )
                )
            elif before_core != core:
                items.append(_item("flags", code, "update", before_core, core))
            else:
                items.append(_item("flags", code, "noop", before_core, core))
        before_overrides = before["overrides"] if before else {}
        for tenant, state in flag["overrides"].items():
            key = f"{code}/override/{tenant}"
            try:
                tenant_row = get_tenant(db, tenant)
                if tenant_row["status"] != "active":
                    raise ValidationError(f"tenant {tenant} is not active")
                if flag["status"] == "retired":
                    raise ValidationError("a retired flag takes no overrides")
            except ValidationError as exc:
                items.append(
                    _item(
                        "flags", key, "conflict", before_overrides.get(tenant), state, exc.message
                    )
                )
                continue
            if tenant not in before_overrides:
                items.append(_item("flags", key, "create", None, state))
            elif before_overrides[tenant] != state:
                items.append(_item("flags", key, "update", before_overrides[tenant], state))
            else:
                items.append(_item("flags", key, "noop", state, state))
        if desired["prune"]:
            for tenant, state in sorted(before_overrides.items()):
                if tenant not in flag["overrides"]:
                    key = f"{code}/override/{tenant}"
                    items.append(_item("flags", key, "delete", state, None, "prune"))
    if desired["prune"]:
        for code, before in sorted(current_map.items()):
            if code not in desired_codes and before["status"] != "retired":
                items.append(_item("flags", code, "delete", before, None, "prune retires the flag"))
    return items


def _diff_cards(
    db: Database, desired: dict[str, Any], current: dict[str, Any]
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    current_map = {card["code"]: card for card in current["rate_cards"]}
    desired_codes: set[str] = set()
    item_codes = {str(row["code"]) for row in db.query("SELECT code FROM items")}
    for card in desired["rate_cards"]:
        code = card["code"]
        desired_codes.add(code)
        before = current_map.get(code)
        missing = sorted({line["item"] for line in card["lines"]} - item_codes)
        if missing:
            items.append(
                _item(
                    "rate_cards",
                    code,
                    "conflict",
                    before,
                    card,
                    f"unknown item(s): {', '.join(missing)}",
                )
            )
            continue
        if card["status"] == "active" and not card["lines"]:
            items.append(
                _item(
                    "rate_cards",
                    code,
                    "conflict",
                    before,
                    card,
                    "an active rate card needs at least one line",
                )
            )
            continue
        if before is None:
            items.append(_item("rate_cards", code, "create", None, card))
        elif before["name"] != card["name"]:
            items.append(
                _item(
                    "rate_cards",
                    code,
                    "conflict",
                    before,
                    card,
                    "rate card name is identity, not config",
                )
            )
        elif before["status"] == "retired" and card["status"] != "retired":
            items.append(
                _item(
                    "rate_cards",
                    code,
                    "conflict",
                    before,
                    card,
                    "a retired rate card cannot return",
                )
            )
        elif before["status"] == "active" and before["lines"] != card["lines"]:
            items.append(
                _item(
                    "rate_cards",
                    code,
                    "conflict",
                    before,
                    card,
                    "active card lines are immutable; price a new card",
                )
            )
        elif before != card:
            items.append(_item("rate_cards", code, "update", before, card))
        else:
            items.append(_item("rate_cards", code, "noop", before, card))
    if desired["prune"]:
        for code, before in sorted(current_map.items()):
            if code not in desired_codes and before["status"] != "retired":
                items.append(
                    _item("rate_cards", code, "delete", before, None, "prune retires the card")
                )
    return items


def diff_config(
    db: Database, document: dict[str, Any], current: dict[str, Any]
) -> list[dict[str, Any]]:
    """Plan items for a validated document against ``current``.

    The caller builds ``current`` (and aligns its prune flag, which
    is intent, not state) so the plan's base hash and this diff
    describe exactly the same snapshot.
    """
    return (
        _diff_config(db, document, current)
        + _diff_flags(db, document, current)
        + _diff_cards(db, document, current)
    )
