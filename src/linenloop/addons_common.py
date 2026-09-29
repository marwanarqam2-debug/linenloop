"""Shared plumbing for the addons round (platform II).

The plugin runtime already registers and runs extensions and the
HTTP API already serves keys and routes; this round is the
governance layer above both and never executes extension code.
Marketplace listings carry a publisher, a category, a trust tier
and exact integer-cent pricing. Listing versions are semantic
versions with a declared compatibility range against platform API
versions. A review pipeline with a checklist and second-person
approval decides what may publish. Sandbox permission manifests
declare capabilities from a closed allowlist and read/write data
scopes per entity kind, scored for risk in basis points against a
policy ceiling per tier. Installations pin a version per tenant
and site with guarded upgrade and downgrade. The API version
registry runs preview, stable, deprecated and sunset with minimum
deprecation notice, and classifies every change. Usage metering
and revenue-share splits reconcile to the cent.

Money is integer USD cents, ratios are basis points, versions are
exact integer triples, and every date a decision depends on is
explicit. Shared record shapes are imported directly from
:mod:`linenloop.records` by each entity module; this module holds
only the vocabularies and arithmetic that are genuinely addons'.
"""

from __future__ import annotations

import re
from datetime import date

from linenloop import validation as v
from linenloop.arithmetic import BPS_WHOLE, bps_amount, ratio_bps, round_div
from linenloop.errors import ConflictError, ValidationError
from linenloop.validation import bps_checker, cents_checker, count_checker

__all__ = [
    "BPS_WHOLE",
    "CAPABILITIES",
    "CAPABILITY_RISK_BPS",
    "CATEGORIES",
    "CHILD_TABLES",
    "CRITERIA",
    "ENTITY_KINDS",
    "MANDATORY_CRITERIA",
    "PRICING_MODELS",
    "TIERS",
    "TIER_CEILINGS",
    "api_label",
    "bps_amount",
    "breaking_between",
    "compat_covers",
    "parse_api_version",
    "parse_semver",
    "ratio_bps",
    "require_bps",
    "require_cents",
    "require_count",
    "require_date_order",
    "risk_band",
    "round_div",
    "semver_text",
    "split_cents",
]

# Child rows carry no code and no audit of their own; the parent
# mutation is audited. The allowlist is the closed set identifiers
# may name, because table names cannot be bound parameters.
CHILD_TABLES = frozenset({"addons_review_checks", "addons_permissions"})
MAX_CENTS = 10**12

CATEGORIES = (
    "reporting",
    "scheduling",
    "billing",
    "inventory",
    "quality",
    "integration",
    "automation",
    "compliance",
)
PRICING_MODELS = ("free", "one_off", "subscription")
# Trust tiers gate the sandbox: a community listing may ask for
# little, a partner listing may ask for more, and the ceiling is
# policy, not a suggestion the reviewer can waive.
TIERS = ("community", "verified", "partner")
# tier -> (risk ceiling bps, max capabilities, network allowed,
# max write scopes). Every manifest is measured against its row.
TIER_CEILINGS: dict[str, tuple[int, int, bool, int]] = {
    "community": (2500, 3, False, 1),
    "verified": (5500, 6, True, 4),
    "partner": (8500, 10, True, 8),
}
# The closed capability allowlist with each capability's risk
# weight. Anything not named here cannot be declared at all, so a
# manifest can never smuggle in a power the sandbox has no rule for.
CAPABILITY_RISK_BPS: dict[str, int] = {
    "read_reports": 300,
    "custom_fields": 500,
    "notifications": 600,
    "scheduled_jobs": 900,
    "webhooks": 1200,
    "file_export": 1400,
    "billing_hooks": 1600,
    "external_sync": 1800,
    "bulk_import": 2000,
    "raw_queries": 3000,
}
CAPABILITIES = tuple(CAPABILITY_RISK_BPS)
# Data scopes are per entity kind, read or write, never both by
# implication: write must be declared and scored on its own.
ENTITY_KINDS = (
    "customers",
    "contracts",
    "orders",
    "inventory",
    "invoices",
    "staff",
    "sites",
    "audit",
)
SCOPE_RISK_BPS = {"read": 200, "write": 700}
NETWORK_EGRESS_RISK_BPS = 1500
# Review checklist criteria; the mandatory four must pass, the
# rest must at least be judged (pass, fail or not applicable).
CRITERIA = (
    "security",
    "privacy",
    "sandbox",
    "compatibility",
    "documentation",
    "support",
    "pricing_clarity",
    "accessibility",
)
MANDATORY_CRITERIA = ("security", "privacy", "sandbox", "compatibility")

require_cents = cents_checker(MAX_CENTS, 0)
require_count = count_checker()
require_bps = bps_checker(BPS_WHOLE)

_SEMVER_RE = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
_API_RE = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")


def parse_semver(value: str, field: str = "version") -> tuple[int, int, int]:
    """An exact ``major.minor.patch`` triple; no ranges, no tags.

    Pre-release and build suffixes are refused rather than sorted
    by a rule nobody here agreed: a marketplace version is three
    integers, compared lexicographically, and that is all.
    """
    cleaned = value.strip()
    match = _SEMVER_RE.match(cleaned)
    if not match:
        raise ValidationError(f"{field} must be a semantic version MAJOR.MINOR.PATCH: {value!r}")
    major, minor, patch = (int(part) for part in match.groups())
    for part in (major, minor, patch):
        v.require_int(part, field, 0, 9999)
    return major, minor, patch


def semver_text(parts: tuple[int, int, int]) -> str:
    """Stored text for a parsed semantic version."""
    return f"{parts[0]}.{parts[1]}.{parts[2]}"


def parse_api_version(value: str, field: str = "api version") -> tuple[int, int]:
    """An exact platform API ``major.minor`` pair."""
    cleaned = value.strip()
    match = _API_RE.match(cleaned)
    if not match:
        raise ValidationError(f"{field} must be an API version MAJOR.MINOR: {value!r}")
    major, minor = (int(part) for part in match.groups())
    v.require_int(major, field, 0, 999)
    v.require_int(minor, field, 0, 999)
    return major, minor


def api_label(major: int, minor: int) -> str:
    """Display label for a platform API version."""
    return f"{major}.{minor}"


def breaking_between(older: tuple[int, int, int], newer: tuple[int, int, int]) -> bool:
    """Whether moving between two semvers crosses a breaking line.

    A major change is breaking. Before 1.0 the minor carries the
    breaking signal, per semver convention, so 0.2 to 0.3 breaks
    while 0.2.1 to 0.2.9 does not.
    """
    if older[0] != newer[0]:
        return True
    return older[0] == 0 and older[1] != newer[1]


def compat_covers(minimum: tuple[int, int], maximum: tuple[int, int], api: tuple[int, int]) -> bool:
    """Whether an API version lies inside an inclusive compat range."""
    return minimum <= api <= maximum


def require_date_order(earlier: date, later: date, earlier_field: str, later_field: str) -> None:
    """Refuse a reversed date pair, naming both fields."""
    if later < earlier:
        raise ValidationError(f"{later_field} must not be before {earlier_field}")


def risk_band(risk_bps: int) -> str:
    """The reporting band for a manifest risk score."""
    if risk_bps >= 7000:
        return "high"
    if risk_bps >= 4000:
        return "elevated"
    if risk_bps >= 1500:
        return "moderate"
    return "low"


def split_cents(net_cents: int, publisher_bps: int) -> tuple[int, int]:
    """(publisher, platform) cents reconciling exactly to the net.

    The publisher share is rounded once, half away from zero; the
    platform takes the remainder, so the two always sum to the net
    and no cent is created or lost by rounding both sides.
    """
    require_cents(net_cents, "net cents")
    require_bps(publisher_bps, "publisher share basis points")
    publisher = bps_amount(net_cents, publisher_bps)
    return publisher, net_cents - publisher


def require_within_ceiling(tier: str, risk_bps: int, what: str) -> None:
    """Refuse a manifest whose risk exceeds its tier's ceiling."""
    ceiling = TIER_CEILINGS[tier][0]
    if risk_bps > ceiling:
        raise ConflictError(
            f"{what} risk {risk_bps} bps exceeds the {tier} ceiling of {ceiling} bps"
        )
