"""PPE categories and the requirements that bind them to wearers.

A category is the kind of protection (respirator, hi-vis vest, cut
gloves) with its inspection interval, maximum service life and
whether a fit test must be current before the wearer counts as
compliant. A requirement says which wearers need how many: scoped
to a customer, optionally narrowed to one site, one contract and/or
one department, effective over a stated date range. Scope that is
not stated is not assumed -- a customer-wide requirement really is
customer-wide, and compliance reads it that way.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop import workwear_common as w
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.records import (
    check_transition,
    ensure_new_code,
    fetch_by_code,
    list_select,
    record_status_change,
)

BODY_AREAS = (
    "head",
    "eyes",
    "hearing",
    "respiratory",
    "hands",
    "body",
    "feet",
    "fall",
    "other",
)
CATEGORY_STATUSES = ("active", "retired")
REQUIREMENT_STATUSES = ("active", "retired")
_TRANSITIONS: dict[str, tuple[str, ...]] = {"active": ("retired",), "retired": ()}

_CATEGORY_SELECT = "SELECT * FROM ppe_categories"
_REQUIREMENT_SELECT = (
    "SELECT r.*, cu.code AS customer_code, s.code AS site_code,"
    " ct.code AS contract_code, cat.code AS category_code"
    " FROM ppe_requirements r"
    " JOIN customers cu ON cu.id = r.customer_id"
    " LEFT JOIN customer_sites s ON s.id = r.site_id"
    " LEFT JOIN contracts ct ON ct.id = r.contract_id"
    " JOIN ppe_categories cat ON cat.id = r.category_id"
)


@mutation
def add_category(
    db: Database,
    actor: str,
    code: str,
    name: str,
    body_area: str,
    inspection_interval_days: int,
    standard_ref: str = "",
    max_service_days: int | None = None,
    requires_fit_test: bool = False,
) -> Row:
    """Register a PPE category with its inspection and life rules.

    The interval is required, never defaulted: a category whose
    inspection cadence nobody stated would silently make every
    asset compliant forever.
    """
    code = v.require_code(code)
    ensure_new_code(db, "ppe_categories", code, "PPE category")
    interval = w.require_count(inspection_interval_days, "inspection interval days", 1, 3650)
    service = (
        w.require_count(max_service_days, "max service days", 1, 36500)
        if max_service_days is not None
        else None
    )
    if service is not None and service < interval:
        raise StateError("max service days must cover at least one inspection interval")
    cursor = db.execute(
        "INSERT INTO ppe_categories (code, name, body_area, standard_ref,"
        " inspection_interval_days, max_service_days, requires_fit_test,"
        " created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            v.require_text(name, "name"),
            v.require_choice(body_area, BODY_AREAS, "body area"),
            v.optional_text(standard_ref, "standard reference", 100),
            interval,
            service,
            1 if requires_fit_test else 0,
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "ppe_category.add",
        "ppe_category",
        int(cursor.lastrowid or 0),
        {"code": code, "body_area": body_area},
    )
    return get_category(db, code)


def get_category(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, _CATEGORY_SELECT + " WHERE code = ?", code, "PPE category", "category code"
    )


def active_category(db: Database, code: str) -> Row:
    """A category new assets/requirements may still reference."""
    category = get_category(db, code)
    if category["status"] != "active":
        raise StateError(f"PPE category {code} is retired")
    return category


def list_categories(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    status = v.check_listing(limit, status, CATEGORY_STATUSES)
    return list_select(db, _CATEGORY_SELECT, "code", limit, ("status", status))


@mutation
def set_category_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, CATEGORY_STATUSES, "status")
    category = get_category(db, code)
    check_transition(str(category["status"]), status, _TRANSITIONS, "PPE category", code)
    if status == "retired":
        open_requirements = db.query_one(
            "SELECT COUNT(*) AS n FROM ppe_requirements"
            " WHERE category_id = ? AND status = 'active'",
            (category["id"],),
        )
        if open_requirements and int(open_requirements["n"]) > 0:
            raise ConflictError(
                f"PPE category {code} still has {open_requirements['n']}"
                " active requirement(s); retire them first"
            )
        issued = db.query_one(
            "SELECT COUNT(*) AS n FROM ppe_assets WHERE category_id = ? AND status = 'issued'",
            (category["id"],),
        )
        if issued and int(issued["n"]) > 0:
            raise ConflictError(f"PPE category {code} has {issued['n']} asset(s) still issued")
    record_status_change(db, actor, "ppe_categories", "ppe_category", code, category, status)
    return get_category(db, code)


@mutation
def add_requirement(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    category_code: str,
    min_quantity: int,
    effective_from: str,
    site_code: str | None = None,
    contract_code: str | None = None,
    department: str = "",
    effective_to: str | None = None,
) -> Row:
    """State that in-scope wearers must hold ``min_quantity`` of a category.

    Overlapping active requirements for the same scope and category
    are refused: two rules for the same wearers would make the
    compliance answer depend on which row was read first.
    """
    code = v.require_code(code)
    ensure_new_code(db, "ppe_requirements", code, "PPE requirement")
    customer = w.active_customer(db, customer_code)
    category = active_category(db, category_code)
    site = w.optional_site(db, customer_code, site_code)
    contract = (
        w.contract_of_customer(db, contract_code, customer_code)
        if contract_code is not None
        else None
    )
    if (
        contract is not None
        and site is not None
        and contract["site_id"]
        not in (
            None,
            site["id"],
        )
    ):
        raise StateError(
            f"contract {contract_code} is for site {contract['site_code']}, not {site_code}"
        )
    quantity = w.require_count(min_quantity, "minimum quantity", 1, 50)
    starts = w.parse_day(effective_from, "effective from")
    ends = w.optional_day(effective_to, "effective to")
    if ends is not None:
        w.check_date_order(starts, ends, "effective from", "effective to")
    department = v.optional_text(department, "department", 100)
    clash = db.query_one(
        "SELECT code FROM ppe_requirements WHERE customer_id = ?"
        " AND category_id = ? AND department = ? AND status = 'active'"
        " AND ((site_id IS NULL AND ? IS NULL) OR site_id = ?)"
        " AND ((contract_id IS NULL AND ? IS NULL) OR contract_id = ?)"
        " AND effective_from <= ?"
        " AND (effective_to IS NULL OR effective_to >= ?)",
        (
            customer["id"],
            category["id"],
            department,
            site["id"] if site else None,
            site["id"] if site else None,
            contract["id"] if contract else None,
            contract["id"] if contract else None,
            ends.isoformat() if ends else "9999-12-31",
            starts.isoformat(),
        ),
    )
    if clash is not None:
        raise ConflictError(
            f"requirement {clash['code']} already covers this scope"
            f" for category {category_code} in that period"
        )
    cursor = db.execute(
        "INSERT INTO ppe_requirements (code, customer_id, site_id, contract_id,"
        " category_id, department, min_quantity, effective_from, effective_to,"
        " created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            customer["id"],
            site["id"] if site else None,
            contract["id"] if contract else None,
            category["id"],
            department,
            quantity,
            starts.isoformat(),
            ends.isoformat() if ends else None,
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "ppe_requirement.add",
        "ppe_requirement",
        int(cursor.lastrowid or 0),
        {"code": code, "customer": customer_code, "category": category_code},
    )
    return get_requirement(db, code)


def get_requirement(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        _REQUIREMENT_SELECT + " WHERE r.code = ?",
        code,
        "PPE requirement",
        "requirement code",
    )


def list_requirements(
    db: Database,
    customer_code: str | None = None,
    category_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, REQUIREMENT_STATUSES)
    return list_select(
        db,
        _REQUIREMENT_SELECT,
        "r.code",
        limit,
        ("cu.code", customer_code),
        ("cat.code", category_code),
        ("r.status", status),
    )


@mutation
def set_requirement_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, REQUIREMENT_STATUSES, "status")
    requirement = get_requirement(db, code)
    check_transition(str(requirement["status"]), status, _TRANSITIONS, "PPE requirement", code)
    record_status_change(
        db, actor, "ppe_requirements", "ppe_requirement", code, requirement, status
    )
    return get_requirement(db, code)
