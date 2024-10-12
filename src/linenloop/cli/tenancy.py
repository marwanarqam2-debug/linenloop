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
                c.spec("code! name! kind:default=operator contact-email notes"),
            ),
            "list": ("list tenants", _tenant_list, c.spec("status kind @limit")),
            "show": ("show one tenant", _tenant_show, c.spec("=code")),
            "update": (
                "update tenant details",
                _tenant_update,
                c.spec("=code name contact-email notes"),
            ),
            "activate": (
                "activate a tenant",
                c.status_handler(tenancy.set_tenant_status, "active"),
                c.spec("=code"),
            ),
            "suspend": (
                "suspend a tenant",
                c.status_handler(tenancy.set_tenant_status, "suspended"),
                c.spec("=code"),
            ),
            "close": (
                "close an empty tenant",
                c.status_handler(tenancy.set_tenant_status, "closed"),
                c.spec("=code"),
            ),
            "assign": (
                "assign an entity to a tenant (exit 1 on related crossings)",
                _tenant_assign,
                c.spec("tenant! kind! ref! note strict:flag"),
            ),
            "reassign": (
                "move an entity to another tenant (exit 1 on crossings)",
                _tenant_reassign,
                c.spec("tenant! kind! ref! strict:flag"),
            ),
            "unassign": (
                "remove an entity from its tenant",
                _tenant_unassign,
                c.spec("kind! ref!"),
            ),
            "members": (
                "list tenant members",
                _tenant_members,
                c.spec("tenant kind @limit"),
            ),
            "owner": (
                "which tenant owns an entity (exit 1 when unassigned)",
                _tenant_owner,
                c.spec("kind! ref!"),
            ),
            "check-pair": (
                "would linking two entities cross tenants (exit 1 when crossed)",
                _tenant_check_pair,
                c.spec("kind-a! ref-a! kind-b! ref-b!"),
            ),
            "isolation": (
                "cross-tenant reference report (exit 1 on violations)",
                _tenant_isolation,
                c.spec("tenant"),
            ),
            "unassigned": (
                "entities with no tenant (exit 1 when any)",
                _tenant_unassigned,
                c.spec("kind @limit"),
            ),
            "summary": ("one tenant at a glance", _tenant_summary, c.spec("=code")),
            "overview": ("registry-wide tenancy counts", _tenant_overview, c.spec()),
        },
    )


def register(groups: SubParsers) -> None:
    _register_tenant(groups)
    tenant_config.register(groups)
    tenancy_branding.register(groups)
