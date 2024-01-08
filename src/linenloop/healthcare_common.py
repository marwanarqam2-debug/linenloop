"""Shared healthcare plumbing: catalogues, strict numbers, row writes.

The vertical hangs off existing customers, sites, items, deliveries,
wash batches and pooled stock. This module owns the closed ward and
method catalogues, strict integer validation (floats and bools are
refused, never coerced), hospital resolution, and allowlisted
insert/update shapes. Values are always bound parameters."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from linenloop import validation as v
from linenloop.customers import get_customer
from linenloop.db import Database, Row, utc_now
from linenloop.errors import StateError, ValidationError
from linenloop.records import check_transition
from linenloop.sites import get_site

WARD_TYPES = (
    "general",
    "surgical",
    "medical",
    "intensive_care",
    "neonatal",
    "maternity",
    "paediatric",
    "isolation",
    "operating_theatre",
    "emergency",
    "outpatient",
    "rehabilitation",
)
# Wards where a protocol that does not require sterile linen is a
# contradiction, not a preference.
STERILE_WARDS = ("intensive_care", "neonatal", "isolation", "operating_theatre")
HOSPITAL_KINDS = ("hospital", "care_home")
SEVERITIES = ("low", "moderate", "high", "critical")

# method -> (min temp, max temp) in tenths of a degree Celsius,
# (min minutes, max minutes) of exposure. A cycle recorded as passed
# outside its method window is refused: the indicator and the physics
# must agree before a pack may call itself sterile.
STERILISATION_METHODS: dict[str, tuple[tuple[int, int], tuple[int, int]]] = {
    "steam": ((1210, 1350), (3, 60)),
    "dry_heat": ((1600, 1800), (30, 240)),
    "ethylene_oxide": ((370, 630), (60, 720)),
    "hydrogen_peroxide": ((450, 550), (28, 75)),
    "gamma": ((150, 350), (60, 1440)),
}

_TABLES = frozenset(
    {
        "ward_protocols",
        "protocol_requirements",
        "compliance_checks",
        "compliance_findings",
        "sterile_pack_types",
        "pack_type_lines",
        "sterile_packs",
        "sterilisation_cycles",
        "cycle_packs",
        "pack_events",
        "pack_recalls",
        "recall_lines",
        "procedure_types",
        "procedure_pack_lines",
        "theatre_cases",
        "case_pack_allocations",
        "outbreaks",
        "outbreak_actions",
        "stock_quarantines",
    }
)


def require_count(value: int, field: str, minimum: int, maximum: int) -> int:
    """A strict integer: bools and floats are refused, not coerced."""
    if type(value) is not int:
        raise ValidationError(f"{field} must be a whole number: {value!r}")
    return v.require_int(value, field, minimum, maximum)


def require_cents(value: int, field: str, maximum: int = 100_000_000) -> int:
    """Integer USD cents, non-negative; fractional cents never enter."""
    return require_count(value, field, 0, maximum)


def require_flag(value: bool, field: str) -> int:
    if type(value) is not bool:
        raise ValidationError(f"{field} must be true or false: {value!r}")
    return 1 if value else 0


def parse_moment_text(value: str, field: str) -> datetime:
    moment = v.parse_moment(value, field)
    if moment.tzinfo is not None:
        raise ValidationError(f"{field} must be a naive local datetime: {value!r}")
    return moment.replace(second=0, microsecond=0)


def moment_text(moment: datetime) -> str:
    return moment.isoformat(timespec="minutes")


def checked_moment(value: str, field: str) -> str:
    return moment_text(parse_moment_text(value, field))


def require_order(earlier: str, later: str, earlier_field: str, later_field: str) -> None:
    if parse_moment_text(later, later_field) < parse_moment_text(earlier, earlier_field):
        raise ValidationError(f"{later_field} must not be before {earlier_field}")


def expiry_date(finished_at: str, shelf_life_days: int) -> str:
    """Sterile expiry: the finish date plus the pack type's shelf life."""
    finished = parse_moment_text(finished_at, "finished at").date()
    return (finished + timedelta(days=shelf_life_days)).isoformat()


def date_of(moment: str, field: str) -> date:
    return parse_moment_text(moment, field).date()


def _checked_table(table: str) -> str:
    if table not in _TABLES:
        raise StateError(f"table {table} is not a healthcare table")
    return table


def _checked_columns(values: dict[str, Any]) -> list[str]:
    columns = list(values)
    if not columns or not all(column.isidentifier() for column in columns):
        raise StateError(f"column list {columns!r} is not plain identifiers")
    return columns


def insert_row(db: Database, table: str, values: dict[str, Any]) -> int:
    """Insert one healthcare row from a column mapping; return its id."""
    columns = _checked_columns(values)
    marks = ", ".join("?" for _ in columns)
    sql = f"INSERT INTO {_checked_table(table)} ({', '.join(columns)}) VALUES ({marks})"  # noqa: S608
    cursor = db.execute(sql, tuple(values[column] for column in columns))
    return int(cursor.lastrowid or 0)


def update_row(db: Database, table: str, row_id: int, values: dict[str, Any]) -> None:
    """Update named columns of one healthcare row by id."""
    columns = _checked_columns(values)
    sets = ", ".join(f"{column} = ?" for column in columns)
    sql = f"UPDATE {_checked_table(table)} SET {sets} WHERE id = ?"  # noqa: S608
    db.execute(sql, (*[values[column] for column in columns], row_id))


def upsert_line(db: Database, table: str, keys: dict[str, Any], values: dict[str, Any]) -> None:
    """Insert or replace a line row keyed by its natural key columns."""
    columns = _checked_columns({**keys, **values})
    marks = ", ".join("?" for _ in columns)
    merged = {**keys, **values}
    sql = f"INSERT OR REPLACE INTO {_checked_table(table)}"
    sql += f" ({', '.join(columns)}) VALUES ({marks})"
    db.execute(sql, tuple(merged[column] for column in columns))


def move_status(
    db: Database,
    actor: str,
    table: str,
    entity: str,
    row: Row,
    target: str,
    transitions: dict[str, tuple[str, ...]],
    label: str,
    extra: dict[str, Any] | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    """Validate and apply a status move, audited as ``<entity>.status``."""
    current = str(row["status"])
    check_transition(current, target, transitions, label, str(row["code"]))
    update_row(db, table, int(row["id"]), {"status": target, **(extra or {})})
    db.audit(
        actor,
        f"{entity}.status",
        entity,
        int(row["id"]),
        detail or {"code": row["code"], "from": current, "to": target},
    )


def resolve_hospital(
    db: Database, customer_code: str, site_code: str | None
) -> tuple[Row, Row | None]:
    """Resolve a hospital/care-home customer and optional active site."""
    customer = get_customer(db, customer_code)
    if customer["kind"] not in HOSPITAL_KINDS:
        raise StateError(
            f"customer {customer_code} is a {customer['kind']};"
            " healthcare records need a hospital or care home"
        )
    if customer["status"] != "active":
        raise StateError(f"customer {customer_code} is {customer['status']}")
    site = None
    if site_code:
        site = get_site(db, customer_code, site_code)
        if site["status"] != "active":
            raise StateError(f"site {customer_code}/{site_code} is {site['status']}")
    return customer, site


def open_outbreak_for(
    db: Database, customer_id: int, site_id: int | None, ward_type: str | None = None
) -> Row | None:
    """The open outbreak covering a customer/site/ward, if one exists.

    An outbreak declared for a whole customer covers every site; one
    declared for a site covers only that site. Ward matching is exact
    when a ward is named, because enhanced laundry for isolation does
    not silently govern maternity.
    """
    return db.query_one(
        "SELECT * FROM outbreaks WHERE customer_id = ?"
        " AND status IN ('declared', 'contained')"
        " AND (site_id IS NULL OR ? IS NULL OR site_id = ?)"
        " AND (? IS NULL OR ward_type = ?)"
        " ORDER BY declared_at, id LIMIT 1",
        (customer_id, site_id, site_id, ward_type, ward_type),
    )


def record_pack_event(
    db: Database,
    actor: str,
    pack: Row,
    event: str,
    to_status: str,
    at: str,
    detail: str = "",
    reference: str = "",
) -> None:
    """Append one pack lifecycle event; pack history is never rewritten."""
    insert_row(
        db,
        "pack_events",
        {
            "pack_id": int(pack["id"]),
            "event": event,
            "from_status": str(pack["status"]),
            "to_status": to_status,
            "reference": v.optional_text(reference, "reference", 100),
            "detail": v.optional_text(detail, "detail", 500),
            "actor": actor,
            "occurred_at": checked_moment(at, "occurred at"),
            "created_at": utc_now(),
        },
    )


def set_pack_status(
    db: Database,
    actor: str,
    pack: Row,
    event: str,
    to_status: str,
    at: str,
    extra: dict[str, Any] | None = None,
    detail: str = "",
    reference: str = "",
) -> None:
    """Move a pack and record the event that explains the move."""
    record_pack_event(db, actor, pack, event, to_status, at, detail, reference)
    update_row(db, "sterile_packs", int(pack["id"]), {"status": to_status, **(extra or {})})
    pack["status"] = to_status


def count_rows(db: Database, sql: str, params: tuple[Any, ...]) -> int:
    row = db.query_one(sql, params)
    return int(row["n"]) if row else 0
