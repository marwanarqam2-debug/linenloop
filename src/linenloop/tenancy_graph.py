"""The reference graph between assignable entities.

Edges are the references isolation is judged on: site to customer,
contract to customer/site/plant, staff to plant, user to staff. Five
bound queries build the whole graph; membership is one more. Split
from :mod:`linenloop.tenancy_members` so assignment, reporting and
guards share one definition of "related".
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database, Row


def _membership_map(db: Database) -> dict[tuple[str, str], str]:
    return {
        (str(row["entity_kind"]), str(row["entity_ref"])): str(row["tenant_code"])
        for row in db.query(
            "SELECT m.entity_kind, m.entity_ref, t.code AS tenant_code"
            " FROM tenant_members m JOIN tenants t ON t.id = m.tenant_id"
        )
    }


def _edges(db: Database) -> list[dict[str, str]]:
    """Every reference between assignable entities, in five queries."""
    edges: list[dict[str, str]] = []

    def add(rows: list[Row], from_kind: str, to_kind: str, relation: str) -> None:
        for row in rows:
            edges.append(
                {
                    "from_kind": from_kind,
                    "from_ref": str(row["from_ref"]),
                    "to_kind": to_kind,
                    "to_ref": str(row["to_ref"]),
                    "relation": relation,
                }
            )

    add(
        db.query(
            "SELECT cu.code || '/' || s.code AS from_ref, cu.code AS to_ref"
            " FROM customer_sites s JOIN customers cu ON cu.id = s.customer_id"
        ),
        "site",
        "customer",
        "site of customer",
    )
    add(
        db.query(
            "SELECT c.code AS from_ref, cu.code AS to_ref FROM contracts c"
            " JOIN customers cu ON cu.id = c.customer_id"
        ),
        "contract",
        "customer",
        "contract for customer",
    )
    add(
        db.query(
            "SELECT c.code AS from_ref, cu.code || '/' || s.code AS to_ref"
            " FROM contracts c JOIN customer_sites s ON s.id = c.site_id"
            " JOIN customers cu ON cu.id = s.customer_id WHERE c.site_id IS NOT NULL"
        ),
        "contract",
        "site",
        "contract at site",
    )
    add(
        db.query(
            "SELECT c.code AS from_ref, p.code AS to_ref FROM contracts c"
            " JOIN plants p ON p.id = c.plant_id WHERE c.plant_id IS NOT NULL"
        ),
        "contract",
        "plant",
        "contract served by plant",
    )
    add(
        db.query(
            "SELECT st.code AS from_ref, p.code AS to_ref FROM staff st"
            " JOIN plants p ON p.id = st.plant_id WHERE st.plant_id IS NOT NULL"
        ),
        "staff",
        "plant",
        "staff at plant",
    )
    add(
        db.query(
            "SELECT code AS from_ref, staff_code AS to_ref FROM app_users WHERE staff_code != ''"
        ),
        "user",
        "staff",
        "user linked to staff",
    )
    return edges


def _related_violations(
    db: Database, kind: str, ref: str, tenant_code: str
) -> list[dict[str, Any]]:
    """Crossings that assigning ``kind ref`` to ``tenant_code`` creates."""
    owners = _membership_map(db)
    violations: list[dict[str, Any]] = []
    for edge in _edges(db):
        ends = (
            (edge["from_kind"], edge["from_ref"], edge["to_kind"], edge["to_ref"]),
            (edge["to_kind"], edge["to_ref"], edge["from_kind"], edge["from_ref"]),
        )
        for this_kind, this_ref, other_kind, other_ref in ends:
            if (this_kind, this_ref) != (kind, ref):
                continue
            other_tenant = owners.get((other_kind, other_ref))
            if other_tenant is not None and other_tenant != tenant_code:
                violations.append(
                    {
                        "relation": edge["relation"],
                        "other_kind": other_kind,
                        "other_ref": other_ref,
                        "other_tenant": other_tenant,
                    }
                )
    return violations
