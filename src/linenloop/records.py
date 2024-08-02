"""Shared record plumbing: code lookup, uniqueness, status transitions.

Every coded entity repeats the same three shapes -- refuse a duplicate
code, fetch by code or raise a typed not-found, and validate a status
move against a transition table. They live here once, with table names
checked against a closed allowlist because identifiers cannot be bound
parameters. Entity-specific guards (open work, credit limits, stock
held) stay in the entity modules where they belong.
"""

from __future__ import annotations

import json
import re

from linenloop.db import Database, Row
from linenloop.errors import ConflictError, NotFoundError, StateError
from linenloop.validation import check_listing, require_code, require_int

_CODED_TABLES = frozenset(
    {
        "customers",
        "items",
        "contracts",
        "deliveries",
        "wash_batches",
        "invoices",
        "charges",
        "rate_cards",
        "vehicles",
        "routes",
        "plants",
        "transfers",
        "repair_orders",
        "machines",
        "wash_schedules",
        "forecast_runs",
        "invoice_runs",
        "credit_notes",
        "customer_payments",
        "staff",
        "training_courses",
        "roster_shifts",
        "defect_codes",
        "inspections",
        "incidents",
        "corrective_actions",
        "suppliers",
        "consumables",
        "purchase_orders",
        "goods_receipts",
        "supplier_invoices",
        "supplier_payments",
        "cycle_counts",
        "tax_jurisdictions",
        "price_indices",
        "contract_renewals",
        "deposits",
        "statement_runs",
        "claims",
        "credit_assessments",
        "meters",
        "load_plans",
        "kpi_snapshots",
        "scan_imports",
        "notification_templates",
        "notification_rules",
        "notification_outbox",
        "generated_documents",
        "service_levels",
        "service_credits",
        "cases",
        "gl_accounts",
        "cost_centres",
        "accounting_periods",
        "journal_entries",
        "budgets",
        "fixed_assets",
        "cashflow_runs",
        "sustainability_targets",
        "textile_disposals",
        "wearers",
        "size_exchanges",
        "room_types",
        "app_users",
        "roles",
        "api_keys",
        "webhook_subscriptions",
        "workflow_instances",
        "approval_requests",
        "approval_policies",
        "delegations",
        "sod_rules",
        "sim_scenarios",
        "sim_runs",
        "report_definitions",
        "report_schedules",
        "report_runs",
        "dq_rules",
        "dq_runs",
        "territories",
        "zones",
        "vehicle_maintenance_events",
        "fuel_purchases",
        "driver_shifts",
        "pod_records",
        "route_exceptions",
        "carriers",
        "carrier_assignments",
        "backup_records",
        "drill_runs",
        "maintenance_runs",
        "benchmark_runs",
        "scale_snapshots",
        "load_fixture_runs",
        "tenants",
        "document_themes",
        "locale_profiles",
        "feature_flags",
        "purchase_plans",
        "supplier_contracts",
        "rebate_claims",
        "consignment_agreements",
        "consignment_payables",
        "vmi_agreements",
        "vmi_proposals",
        "tunnel_washers",
        "tunnel_runs",
        "sequence_plans",
        "labour_operations",
        "time_studies",
        "line_balance_studies",
        "oee_loss_categories",
        "oee_events",
        "oee_runs",
        "onboarding_templates",
        "onboarding_plans",
        "health_score_configs",
        "health_snapshots",
        "churn_assessments",
        "qbr_packs",
        "reference_customers",
        "reference_visits",
        "risk_entries",
        "risk_controls",
        "risk_reviews",
        "bcp_plans",
        "bcp_dependencies",
        "bcp_exercises",
        "bcp_findings",
        "insurance_policies",
        "corporate_insurance_claims",
        "audit_engagements",
        "audit_findings",
        "compliance_obligations",
        "compliance_occurrences",
        "compliance_evidence",
        "cohort_runs",
        "anomaly_runs",
        "elasticity_runs",
        "churn_model_runs",
        "experiments",
        "textile_specs",
        "textile_programmes",
        "textile_compatibility_checks",
        "textile_lab_tests",
        "textile_repair_assessments",
        "textile_design_proposals",
        "energy_tariffs",
        "tariff_comparisons",
        "shift_plans",
        "heat_exchangers",
        "heat_recovery_runs",
        "reclaim_tanks",
        "water_reuse_runs",
        "dr_events",
        "abatement_measures",
        "abatement_curve_runs",
        "workforce_skills",
        "skill_requirements",
        "open_shifts",
        "overtime_plans",
        "payroll_runs",
        "absence_cases",
        "tender_opportunities",
        "tender_competitors",
        "tender_price_buildups",
        "margin_bands",
        "quote_approvals",
        "contract_variations",
        "price_experiments",
        "abc_cost_pools",
        "plugins",
        "connectors",
        "connector_runs",
        "jobs",
        "job_runs",
        "config_exports",
        "config_change_sets",
        "diagnostics_bundles",
        "ward_protocols",
        "compliance_checks",
        "sterile_pack_types",
        "sterile_packs",
        "sterilisation_cycles",
        "pack_recalls",
        "procedure_types",
        "theatre_cases",
        "outbreaks",
        "stock_quarantines",
        "occupancy_forecasts",
        "occupancy_demand_runs",
        "event_packages",
        "event_orders",
        "event_bills",
        "towel_programmes",
        "towel_exchange_points",
        "towel_exchanges",
        "towel_counts",
        "event_tasks",
        "season_profiles",
        "staffing_plans",
        "ppe_categories",
        "ppe_requirements",
        "ppe_assets",
        "ppe_issues",
        "ppe_inspections",
        "ppe_fit_tests",
        "ppe_escalations",
        "personalisation_specs",
        "personalisation_orders",
        "locker_banks",
        "lockers",
        "locker_assignments",
        "collection_rounds",
        "cost_models",
        "cost_scenarios",
        "dock_doors",
        "supplier_delivery_windows",
        "dock_appointments",
        "crossdock_lanes",
        "crossdock_shipments",
        "returns_centres",
        "returns_intakes",
        "returns_dispositions",
        "trolleys",
        "trolley_maintenance",
        "bank_accounts",
        "bank_transfers",
        "currencies",
        "payment_gateways",
        "settlement_batches",
        "dunning_policies",
        "dunning_runs",
        "payment_promises",
        "revenue_schedules",
        "revenue_recognition_entries",
        "restaurant_groups",
        "fb_programmes",
        "fb_service_days",
        "chef_assignments",
        "hygiene_audits",
        "soil_assessments",
        "fb_loss_events",
        "fb_menu_seasons",
        "fb_billing_runs",
        "careedu_institutions",
        "careedu_houses",
        "careedu_people",
        "careedu_bags",
        "careedu_garments",
        "careedu_segregation_rules",
        "careedu_collections",
        "careedu_collectors",
        "careedu_handovers",
        "careedu_terms",
        "careedu_demand_profiles",
        "careedu_plans",
        "careedu_subscriptions",
        "careedu_lockers",
        "careedu_drops",
        "careedu_lost_property",
        "careedu_charges",
    }
)


def ensure_new_code(db: Database, table: str, code: str, label: str) -> None:
    """Refuse ``code`` if a row in ``table`` already carries it."""
    if table not in _CODED_TABLES:
        raise StateError(f"table {table} is not a coded entity table")
    if db.query_one(f"SELECT id FROM {table} WHERE code = ?", (code,)):  # noqa: S608
        raise ConflictError(f"{label} code already exists: {code}")


def fetch_by_code(db: Database, sql: str, code: str, label: str, field: str = "code") -> Row:
    """Run a by-code query, raising the typed not-found when absent."""
    row = db.query_one(sql, (require_code(code, field),))
    if row is None:
        raise NotFoundError(f"no such {label}: {code}")
    return row


def check_transition(
    current: str,
    target: str,
    transitions: dict[str, tuple[str, ...]],
    label: str,
    code: str,
) -> None:
    """Validate a status move, including the already-there case."""
    if target == current:
        raise StateError(f"{label} {code} is already {target}")
    if target not in transitions[current]:
        raise StateError(f"{label} {code} cannot move from {current} to {target}")


def record_status_change(
    db: Database,
    actor: str,
    table: str,
    entity: str,
    code: str,
    row: Row,
    status: str,
    detail: dict[str, object] | None = None,
) -> None:
    """Apply a coded entity's status move and audit it.

    Transition validation and entity-specific guards run before this
    call, in that order; what remains -- the update and the
    ``<entity>.status`` audit entry -- is identical for every coded
    entity and lives here once. The audit detail defaults to
    code/from/to; entities whose trail historically carries a
    different shape pass it explicitly.
    """
    if table not in _CODED_TABLES:
        raise StateError(f"table {table} is not a coded entity table")
    current = str(row["status"])
    db.execute(f"UPDATE {table} SET status = ? WHERE id = ?", (status, row["id"]))  # noqa: S608
    db.audit(
        actor,
        f"{entity}.status",
        entity,
        int(row["id"]),
        detail if detail is not None else {"code": code, "from": current, "to": status},
    )


def optional_where(*filters: tuple[str, object]) -> tuple[str, tuple[object, ...]]:
    """Build ``WHERE (? IS NULL OR col = ?) AND ...`` for optional filters.

    Column expressions are code literals, validated to plain identifiers
    (optionally table-qualified) because they cannot be bound parameters.
    """
    clauses: list[str] = []
    params: list[object] = []
    for column, value in filters:
        parts = column.split(".")
        if len(parts) > 2 or not all(part.isidentifier() for part in parts):
            raise StateError(f"filter column {column!r} is not a plain identifier")
        clauses.append(f"(? IS NULL OR {column} = ?)")
        params.extend((value, value))
    if not clauses:
        return "", ()
    return " WHERE " + " AND ".join(clauses), tuple(params)


def sum_query(db: Database, sql: str, params: tuple[object, ...]) -> int:
    """Run an aggregate query aliased ``total``; NULL reads as zero."""
    row = db.query_one(sql, params)
    return int(row["total"]) if row and row["total"] is not None else 0


def list_coded_columns(
    db: Database, table: str, columns: str, limit: int, *filters: tuple[str, object]
) -> list[Row]:
    """List a coded table with an explicit column list.

    Entities carrying secrets (password hashes, signing secrets) must
    never SELECT *: the caller names the safe columns, validated as
    plain identifiers because they cannot be bound parameters.
    """
    if table not in _CODED_TABLES:
        raise StateError(f"table {table} is not a coded entity table")
    names = [name.strip() for name in columns.split(",")]
    # Plain identifiers, plus the one derived shape secret-bearing
    # entities need: "(secret_column <> '') AS has_secret".
    derived = re.compile(r"^\([A-Za-z_][A-Za-z0-9_]* <> ''\) AS [A-Za-z_][A-Za-z0-9_]*$")
    if not names or not all(name.isidentifier() or derived.match(name) for name in names):
        raise StateError(f"column list {columns!r} is not plain identifiers")
    require_int(limit, "limit", 1, 10000)
    where, params = optional_where(*filters)
    sql = f"SELECT {', '.join(names)} FROM {table}{where} ORDER BY code LIMIT ?"  # noqa: S608
    return db.query(sql, (*params, limit))


def list_coded(db: Database, table: str, limit: int, *filters: tuple[str, object]) -> list[Row]:
    """List a coded table by code with optional equality filters."""
    if table not in _CODED_TABLES:
        raise StateError(f"table {table} is not a coded entity table")
    return list_select(db, f"SELECT * FROM {table}", "code", limit, *filters)  # noqa: S608


def _check_order_by(order_by: str) -> str:
    """Validate an ORDER BY list of plain (qualified) identifiers."""
    terms = [term.strip() for term in order_by.split(",")]
    for term in terms:
        column, _, direction = term.partition(" ")
        parts = column.split(".")
        if len(parts) > 2 or not all(part.isidentifier() for part in parts):
            raise StateError(f"order column {column!r} is not a plain identifier")
        if direction and direction.upper() not in {"ASC", "DESC"}:
            raise StateError(f"order direction {direction!r} is not ASC or DESC")
    if not terms or not all(terms):
        raise StateError("order_by must name at least one column")
    return ", ".join(terms)


def list_select(
    db: Database, select: str, order_by: str, limit: int, *filters: tuple[str, object]
) -> list[Row]:
    """List rows from a module's joined ``_SELECT`` with optional filters.

    The joined-list shape -- optional equality filters, a fixed order,
    a bound limit -- was repeated in every entity module; it lives
    here once. ``select`` is a code literal from the owning module
    (never user input, exactly like ``fetch_by_code``'s SQL); filter
    columns and order terms are validated plain identifiers because
    they cannot be bound parameters, and every value is bound.
    """
    require_int(limit, "limit", 1, 10000)
    where, params = optional_where(*filters)
    sql = f"{select}{where} ORDER BY {_check_order_by(order_by)} LIMIT ?"
    return db.query(sql, (*params, limit))


def list_by_status(
    db: Database,
    select: str,
    alias: str,
    statuses: tuple[str, ...],
    status: str | None,
    limit: int,
    order_by: str | None = None,
) -> list[Row]:
    """List a joined ``_SELECT`` filtered by one validated status.

    The energy round's five list functions were this shape verbatim;
    the status vocabulary and table alias are the only real inputs.
    """
    cleaned = check_listing(limit, status, statuses)
    return list_select(db, select, order_by or f"{alias}.code", limit, (f"{alias}.status", cleaned))


def list_child_rows(
    db: Database,
    table: str,
    fk_column: str,
    fk_value: int,
    limit: int,
    *,
    newest_first: bool = False,
) -> list[Row]:
    """List child rows of one parent, oldest or newest first.

    Event/run history tables repeat this shape; identifiers are
    validated plain names because they cannot be bound parameters.
    """
    if not table.isidentifier() or not fk_column.isidentifier():
        raise StateError(f"child table {table!r}.{fk_column!r} is not plain identifiers")
    require_int(limit, "limit", 1, 10000)
    direction = "DESC" if newest_first else "ASC"
    sql = f"SELECT * FROM {table} WHERE {fk_column} = ? ORDER BY id {direction} LIMIT ?"  # noqa: S608
    return db.query(sql, (fk_value, limit))


def list_coded_by_status(
    db: Database, table: str, statuses: tuple[str, ...], status: str | None, limit: int
) -> list[Row]:
    """List a coded table filtered by one validated status."""
    cleaned = check_listing(limit, status, statuses)
    return list_coded(db, table, limit, ("status", cleaned))


def fetch_customer_assessment(db: Database, table: str, label: str, code: str) -> Row:
    """Fetch a customer assessment row with its factors decoded.

    Credit and churn assessments share the shape (customer join plus
    a JSON factors column); the table is validated as a coded entity
    table because identifiers cannot be bound parameters.
    """
    if table not in _CODED_TABLES:
        raise StateError(f"table {table} is not a coded entity table")
    row = fetch_by_code(
        db,
        f"SELECT a.*, cu.code AS customer_code FROM {table} a"  # noqa: S608
        " JOIN customers cu ON cu.id = a.customer_id WHERE a.code = ?",
        code,
        label,
        "assessment code",
    )
    row["factors"] = json.loads(str(row["factors"]))
    return row


def insert_audited(
    db: Database,
    actor: str,
    table: str,
    entity: str,
    action: str,
    values: dict[str, object],
    detail: dict[str, object] | None = None,
    allowed: frozenset[str] | None = None,
) -> int:
    """Insert one row and audit it; the one audited write shape.

    ``allowed`` is the caller's closed table allowlist (identifiers
    cannot be bound parameters); it defaults to the coded-entity
    tables. Column names are validated plain identifiers; values
    always are bound. The audit detail defaults to the row's code
    when it carries one.
    """
    if table not in (_CODED_TABLES if allowed is None else allowed):
        raise StateError(f"table {table} is not an allowed audited table")
    columns = tuple(values)
    if not columns or not all(name.isidentifier() for name in columns):
        raise StateError(f"insert columns {columns!r} are not plain identifiers")
    marks = ", ".join("?" for _ in columns)
    cursor = db.execute(
        f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({marks})",  # noqa: S608
        tuple(values[name] for name in columns),
    )
    row_id = int(cursor.lastrowid or 0)
    if detail is None:
        code = values.get("code")
        detail = {"code": code} if isinstance(code, str) else {}
    db.audit(actor, action, entity, row_id, detail)
    return row_id


def insert_coded(
    db: Database,
    actor: str,
    table: str,
    entity: str,
    values: dict[str, object],
    detail: dict[str, object] | None = None,
    action: str | None = None,
) -> int:
    """Insert one coded row and audit its creation; return the row id.

    Entity-specific validation runs before this call, in the owning
    module, exactly as with :func:`record_status_change`.
    """
    return insert_audited(db, actor, table, entity, action or f"{entity}.create", values, detail)


def create_coded(
    db: Database,
    actor: str,
    table: str,
    entity: str,
    label: str,
    values: dict[str, object],
    detail: dict[str, object] | None = None,
    action: str | None = None,
) -> int:
    """Refuse a duplicate code, then insert and audit the new row.

    The full creator tail for coded entities: uniqueness check against
    ``values["code"]``, insert, ``<entity>.create`` audit. Returns the
    new row id; the caller re-fetches through its own getter so joined
    or derived fields are shaped in exactly one place.
    """
    code = values.get("code")
    if not isinstance(code, str) or not code:
        raise StateError(f"create_coded for {table} needs a non-blank code value")
    ensure_new_code(db, table, code, label)
    return insert_coded(db, actor, table, entity, values, detail, action)


def column_tuple(names: str) -> tuple[str, ...]:
    """Column names from a space-separated declaration.

    Export specs declare hundreds of columns; one string per table
    keeps the declaration readable without a line per column.
    """
    columns = tuple(names.split())
    if not columns or not all(name.isidentifier() for name in columns):
        raise StateError(f"column list {names!r} is not plain identifiers")
    return columns


def _checked_child(table: str, values: dict[str, object], allowed: frozenset[str]) -> list[str]:
    if table not in allowed:
        raise StateError(f"table {table} is not an allowed child table")
    columns = list(values)
    if not columns or not all(column.isidentifier() for column in columns):
        raise StateError(f"column list {columns!r} is not plain identifiers")
    return columns


def insert_child(
    db: Database, table: str, values: dict[str, object], allowed: frozenset[str]
) -> int:
    """Insert one child/line row from a column mapping; return its id.

    Child rows carry no code and no audit entry of their own -- the
    parent mutation is audited -- but the insert shape repeats in
    every vertical. The caller passes its closed table allowlist
    because identifiers cannot be bound parameters; values always are.
    """
    columns = _checked_child(table, values, allowed)
    marks = ", ".join("?" for _ in columns)
    cursor = db.execute(
        f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({marks})",  # noqa: S608
        tuple(values[column] for column in columns),
    )
    return int(cursor.lastrowid or 0)


def update_child(
    db: Database, table: str, row_id: int, values: dict[str, object], allowed: frozenset[str]
) -> None:
    """Update named columns of one child row by id (allowlisted table)."""
    columns = _checked_child(table, values, allowed)
    sets = ", ".join(f"{column} = ?" for column in columns)
    db.execute(
        f"UPDATE {table} SET {sets} WHERE id = ?",  # noqa: S608
        (*[values[column] for column in columns], row_id),
    )


def upsert_child(
    db: Database,
    table: str,
    keys: dict[str, object],
    values: dict[str, object],
    allowed: frozenset[str],
) -> None:
    """Insert or replace a line row keyed by its natural key columns."""
    merged = {**keys, **values}
    columns = _checked_child(table, merged, allowed)
    marks = ", ".join("?" for _ in columns)
    db.execute(
        f"INSERT OR REPLACE INTO {table} ({', '.join(columns)}) VALUES ({marks})",  # noqa: S608
        tuple(merged[column] for column in columns),
    )
