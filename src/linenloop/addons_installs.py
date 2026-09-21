"""Installations: a tenant and site pinned to one approved version.

An installation binds a tenant and site to a listing at an exact
pinned version, running against a named platform API version.
Installing checks the whole chain -- listing published, version
approved, manifest approved, API inside the version's declared
compatibility range and not sunset -- because an install that
cannot run is worse than a refused one. One installation per
tenant, site and listing: a second row would split metering and
revenue between two pins nobody chose between.

Upgrades and downgrades move the pin under rules. Moving to the
same version is refused. A downgrade across a breaking line is
refused outright, because data written by the newer major may
not read back. An upgrade across a breaking line needs an
explicit acknowledgement flag, so the tenant's consent to the
break is recorded rather than assumed. Enable and disable are
ordinary moves; uninstall is terminal for the row, and a tenant
returning installs afresh under a new code after the old row is
removed from the unique slot by uninstalling -- the slot is held
by the row, so reinstallation reuses the row through enable only
when it was merely disabled.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.addons_api import api_parts, get_api_version
from linenloop.addons_common import breaking_between, require_count
from linenloop.addons_versions import (
    get_version,
    require_installable_version,
    version_parts,
)
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    stamp,
)

INSTALL_STATUSES = ("enabled", "disabled", "uninstalled")
_INSTALL_SELECT = (
    "SELECT x.*, l.code AS listing_code, l.title AS listing_title,"
    " ver.code AS version_code, ver.semver, a.code AS api_code,"
    " a.major AS api_major, a.minor AS api_minor, a.status AS api_status"
    " FROM addons_installations x"
    " JOIN addons_listings l ON l.id = x.listing_id"
    " JOIN addons_listing_versions ver ON ver.id = x.version_id"
    " JOIN addons_api_versions a ON a.id = x.api_version_id"
)


def _decorate(row: Row) -> Row:
    row["api_label"] = f"{row['api_major']}.{row['api_minor']}"
    return row


@mutation
def add_installation(
    db: Database,
    actor: str,
    code: str,
    version_code: str,
    api_code: str,
    tenant: str,
    site: str,
    on: str,
    seats: int = 1,
) -> Row:
    """Install an approved version for a tenant site, pinned."""
    code = v.require_code(code, "installation code")
    api = get_api_version(db, api_code)
    if api["status"] == "sunset":
        raise ConflictError(f"api version {api_code} is sunset; nothing new installs against it")
    version = require_installable_version(db, version_code, api_parts(api))
    tenant_code = v.require_code(tenant, "tenant code")
    site_code = v.require_code(site, "site code")
    day = v.parse_date(on, "install date")
    require_count(seats, "seats", 1, 100000)
    existing = db.query_one(
        "SELECT code, status FROM addons_installations"
        " WHERE tenant = ? AND site = ? AND listing_id = ?",
        (tenant_code, site_code, version["listing_id"]),
    )
    if existing:
        raise ConflictError(
            f"{tenant_code}/{site_code} already has installation"
            f" {existing['code']} ({existing['status']}) for"
            f" {version['listing_code']}"
        )
    create_coded(
        db,
        actor,
        "addons_installations",
        "addons_installation",
        "installation",
        {
            "code": code,
            "listing_id": version["listing_id"],
            "version_id": version["id"],
            "api_version_id": api["id"],
            "tenant": tenant_code,
            "site": site_code,
            "installed_on": day.isoformat(),
            "installed_by": actor,
            "seats": seats,
            "created_by": actor,
            "created_at": stamp(),
        },
        {
            "code": code,
            "version": version_code,
            "tenant": tenant_code,
            "site": site_code,
        },
    )
    return get_installation(db, code)


def get_installation(db: Database, code: str) -> Row:
    return _decorate(fetch_coded_row(db, _INSTALL_SELECT, code, "installation"))


def list_installations(
    db: Database,
    status: str | None = None,
    listing_code: str | None = None,
    tenant: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, INSTALL_STATUSES)
    listing = v.require_code(listing_code, "listing code") if listing_code else None
    tenant_code = v.require_code(tenant, "tenant code") if tenant else None
    rows = list_select(
        db,
        _INSTALL_SELECT,
        "x.tenant, x.site, l.code",
        limit,
        ("x.status", cleaned),
        ("l.code", listing),
        ("x.tenant", tenant_code),
    )
    return [_decorate(row) for row in rows]


@mutation
def move_installation(db: Database, actor: str, code: str, status: str, on: str = "") -> Row:
    """Enable, disable or uninstall an installation.

    Uninstall refuses while an open usage period is unclosed, so
    metering is settled before the pin disappears. Enabling
    re-checks the pinned version is still approved and its API
    not sunset: a version suspended while disabled must not come
    back to life by a status flip.
    """
    install = get_installation(db, code)
    target = v.require_choice(status, INSTALL_STATUSES, "status")
    if target == install["status"]:
        raise StateError(f"installation {code} is already {target}")
    if install["status"] == "uninstalled":
        raise StateError(f"installation {code} is uninstalled; install afresh")
    if on.strip():
        day = v.parse_date(on, "move date")
        if day < date.fromisoformat(str(install["installed_on"])):
            raise ValidationError("move date must not be before the install date")
    if target == "enabled":
        version = get_version(db, str(install["version_code"]))
        if version["status"] != "approved":
            raise ConflictError(
                f"pinned version {install['version_code']} is"
                f" {version['status']}; it cannot be enabled"
            )
        if install["api_status"] == "sunset":
            raise ConflictError(
                f"api version {install['api_code']} is sunset; migrate before enabling"
            )
    if target == "uninstalled":
        open_usage = db.query_one(
            "SELECT COUNT(*) AS n FROM addons_usage WHERE installation_id = ? AND status = 'open'",
            (install["id"],),
        )
        if open_usage and int(open_usage["n"]) > 0:
            raise StateError(
                f"installation {code} has {open_usage['n']} open usage"
                " period(s); close metering before uninstalling"
            )
    db.execute(
        "UPDATE addons_installations SET status = ? WHERE id = ?",
        (target, install["id"]),
    )
    audit_row(
        db,
        actor,
        "addons_installation.status",
        "addons_installation",
        int(install["id"]),
        {"code": code, "from": install["status"], "to": target},
    )
    return get_installation(db, code)


@mutation
def change_installation_version(
    db: Database,
    actor: str,
    code: str,
    version_code: str,
    on: str,
    acknowledge_breaking: bool = False,
) -> Row:
    """Upgrade or downgrade the pinned version under semver rules.

    The target must belong to the same listing, be installable
    against the installation's API version, and differ from the
    current pin. Downgrading across a breaking line is refused;
    upgrading across one needs the acknowledgement flag, recorded
    in the audit detail so consent is provable later.
    """
    install = get_installation(db, code)
    if install["status"] == "uninstalled":
        raise StateError(f"installation {code} is uninstalled; install afresh")
    day = v.parse_date(on, "change date")
    if day < date.fromisoformat(str(install["installed_on"])):
        raise ValidationError("change date must not be before the install date")
    api = get_api_version(db, str(install["api_code"]))
    target = require_installable_version(db, version_code, api_parts(api))
    if int(target["listing_id"]) != int(install["listing_id"]):
        raise ConflictError(
            f"version {version_code} belongs to {target['listing_code']},"
            f" not {install['listing_code']}"
        )
    current = get_version(db, str(install["version_code"]))
    here, there = version_parts(current), version_parts(target)
    if there == here:
        raise StateError(f"installation {code} already pins version {current['semver']}")
    breaking = breaking_between(here, there)
    direction = "upgrade" if there > here else "downgrade"
    if breaking and direction == "downgrade":
        raise ConflictError(
            f"downgrading {code} from {current['semver']} to"
            f" {target['semver']} crosses a breaking line; refused"
        )
    if breaking and not acknowledge_breaking:
        raise ConflictError(
            f"upgrading {code} from {current['semver']} to"
            f" {target['semver']} crosses a breaking line;"
            " acknowledge it explicitly"
        )
    db.execute(
        "UPDATE addons_installations SET version_id = ? WHERE id = ?",
        (target["id"], install["id"]),
    )
    audit_row(
        db,
        actor,
        f"addons_installation.{direction}",
        "addons_installation",
        int(install["id"]),
        {
            "code": code,
            "from_version": current["semver"],
            "to_version": target["semver"],
            "breaking": breaking,
            "acknowledged": acknowledge_breaking,
            "on": day.isoformat(),
        },
    )
    return get_installation(db, code)
