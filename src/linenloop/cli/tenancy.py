"""Tenancy command groups: tenant, theme, locale (config is sibling)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import tenancy, tenancy_isolation, tenancy_members
from linenloop.cli import common as c
from linenloop.cli import tenancy_branding, tenant_config
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, flag = c.required, c.integer, c.flag
LIMIT = c.LIMIT_ARG


# --- tenant ---------------------------------------------------------------


def _tenant_add(db: Database, a: Args) -> Result:
    return (
        tenancy.add_tenant(
            db,
            c.actor_from(a),
            a.code,
            a.name,
            a.kind,
            a.contact_email or "",
            a.notes or "",
        ),
        0,
    )


_tenant_list = c.call_handler(tenancy.list_tenants, "status", "kind", "limit")


_tenant_show = c.call_handler(tenancy.get_tenant, "code")


_tenant_update = c.call_handler(
    tenancy.update_tenant, "code", "name", "contact_email", "notes", actor=True
)


def _tenant_assign(db: Database, a: Args) -> Result:
    result = tenancy_members.assign_entity(
        db, c.actor_from(a), a.tenant, a.kind, a.ref, a.note or "", strict=a.strict
    )
    return result, 1 if result["related_violations"] else 0


_tenant_reassign = c.call_handler(
    tenancy_members.reassign_entity,
    "tenant",
    "kind",
    "ref",
    actor=True,
    kw={"strict": "strict"},
    negative_key="related_violations",
)


_tenant_unassign = c.call_handler(tenancy_members.unassign_entity, "kind", "ref", actor=True)


_tenant_members = c.call_handler(tenancy_members.list_members, "tenant", "kind", "limit")


def _tenant_owner(db: Database, a: Args) -> Result:
    owner = tenancy_members.tenant_of(db, a.kind, a.ref)
    return {"entity_kind": a.kind, "entity_ref": a.ref, "tenant_code": owner or ""}, (
        0 if owner else 1
    )


_tenant_check_pair = c.call_handler(
    tenancy_isolation.check_pair, "kind_a", "ref_a", "kind_b", "ref_b", negative_unless_key="ok"
)


_tenant_isolation = c.call_handler(
    tenancy_isolation.isolation_report, "tenant", negative_unless_key="ok"
)


def _tenant_unassigned(db: Database, a: Args) -> Result:
    rows = tenancy_isolation.unassigned_entities(db, a.kind, a.limit)
    return rows, 1 if rows else 0


_tenant_summary = c.call_handler(tenancy.tenant_summary, "code")


_tenant_overview = c.call_handler(tenancy.tenancy_overview)


def _register_tenant(groups: SubParsers) -> None:
    g = c.add_group(groups, "tenant", "tenants, membership and isolation")
    c.register_table(
        g,
        {
            "add": (
                "register a tenant",
                _tenant_add,
                (
                    req("--code"),
                    req("--name"),
                    c.defaulted("--kind", "operator"),
                    "--contact-email",
                    "--notes",
                ),
            ),
            "list": ("list tenants", _tenant_list, ("--status", "--kind", LIMIT)),
            "show": ("show one tenant", _tenant_show, ("code",)),
            "update": (
                "update tenant details",
                _tenant_update,
                ("code", "--name", "--contact-email", "--notes"),
            ),
            "activate": (
                "activate a tenant",
                c.status_handler(tenancy.set_tenant_status, "active"),
                ("code",),
            ),
            "suspend": (
                "suspend a tenant",
                c.status_handler(tenancy.set_tenant_status, "suspended"),
                ("code",),
            ),
            "close": (
                "close an empty tenant",
                c.status_handler(tenancy.set_tenant_status, "closed"),
                ("code",),
            ),
            "assign": (
                "assign an entity to a tenant (exit 1 on related crossings)",
                _tenant_assign,
                (
                    req("--tenant"),
                    req("--kind"),
                    req("--ref"),
                    "--note",
                    flag("--strict"),
                ),
            ),
            "reassign": (
                "move an entity to another tenant (exit 1 on crossings)",
                _tenant_reassign,
                (req("--tenant"), req("--kind"), req("--ref"), flag("--strict")),
            ),
            "unassign": (
                "remove an entity from its tenant",
                _tenant_unassign,
                (req("--kind"), req("--ref")),
            ),
            "members": (
                "list tenant members",
                _tenant_members,
                ("--tenant", "--kind", LIMIT),
            ),
            "owner": (
                "which tenant owns an entity (exit 1 when unassigned)",
                _tenant_owner,
                (req("--kind"), req("--ref")),
            ),
            "check-pair": (
                "would linking two entities cross tenants (exit 1 when crossed)",
                _tenant_check_pair,
                (req("--kind-a"), req("--ref-a"), req("--kind-b"), req("--ref-b")),
            ),
            "isolation": (
                "cross-tenant reference report (exit 1 on violations)",
                _tenant_isolation,
                ("--tenant",),
            ),
            "unassigned": (
                "entities with no tenant (exit 1 when any)",
                _tenant_unassigned,
                ("--kind", LIMIT),
            ),
            "summary": ("one tenant at a glance", _tenant_summary, ("code",)),
            "overview": ("registry-wide tenancy counts", _tenant_overview, ()),
        },
    )


def register(groups: SubParsers) -> None:
    _register_tenant(groups)
    tenant_config.register(groups)
    tenancy_branding.register(groups)
