"""CSV interchange: one file per entity, documented columns, loud errors.

Operators live in spreadsheets; this is the bridge. Each entity has a
declared column spec (name, kind, required) that drives both export and
import, so the file you export is the file you can edit and re-import.
Money columns are decimal amounts (``1.85``), dates are ISO, booleans are
``true``/``false``. Import goes through the domain creators -- every rule
that applies to the CLI applies to a row -- and reports failures by row
number instead of dropping them. Unknown or missing columns refuse the
whole file: a renamed header must never silently lose a field.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Any

from linenloop.csv_specs import ENTITIES, Column, EntitySpec
from linenloop.db import Database, require_actor
from linenloop.errors import EnvironmentError_, PartialError, ValidationError
from linenloop.money import format_cents, parse_cents
from linenloop.validation import parse_date

__all__ = ["ENTITIES", "Column", "EntitySpec"]


def entity_spec(entity: str) -> EntitySpec:
    spec = ENTITIES.get(entity.strip().lower())
    if spec is None:
        raise ValidationError(
            f"unknown CSV entity {entity!r}; choose from {', '.join(sorted(ENTITIES))}"
        )
    return spec


def _format_value(column: Column, value: Any) -> str:
    if value is None:
        return ""
    if column.kind == "cents":
        return format_cents(int(value))
    if column.kind == "bool":
        return "true" if int(value) else "false"
    return str(value)


def export_csv(db: Database, entity: str) -> str:
    """Render one entity as CSV text with the declared header."""
    spec = entity_spec(entity)
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(spec.header)
    for row in db.query(spec.export_sql):
        writer.writerow([_format_value(column, row[column.name]) for column in spec.columns])
    return output.getvalue()


def write_csv_export(db: Database, entity: str, path: str | Path) -> Path:
    target = Path(path)
    try:
        target.write_text(export_csv(db, entity), encoding="utf-8")
    except OSError as exc:
        raise EnvironmentError_(f"cannot write CSV export {path}: {exc}") from exc
    return target


def parse_csv_text(entity: str, text: str) -> list[dict[str, Any]]:
    """Parse and type-check CSV rows; every problem names its row.

    Row numbers count the header as row 1, matching spreadsheet rows.
    Returns typed values keyed by column name; empty optional cells are
    ``None`` so callers apply their own defaults explicitly.
    """
    spec = entity_spec(entity)
    reader = csv.reader(io.StringIO(text))
    rows = [row for row in reader if row and any(cell.strip() for cell in row)]
    if not rows:
        raise ValidationError(f"{entity} CSV is empty; expected a header row")
    header = [cell.strip() for cell in rows[0]]
    unknown = [name for name in header if name not in spec.header]
    if unknown:
        raise ValidationError(f"unknown column(s) {unknown} for {entity}; expected {spec.header}")
    missing = [
        column.name for column in spec.columns if column.required and column.name not in header
    ]
    if missing:
        raise ValidationError(f"missing required column(s) {missing} for {entity}")
    if len(set(header)) != len(header):
        raise ValidationError(f"{entity} CSV header has duplicate columns")
    parsed: list[dict[str, Any]] = []
    errors: list[str] = []
    for index, raw in enumerate(rows[1:], start=2):
        if len(raw) != len(header):
            errors.append(f"row {index}: {len(raw)} fields, header has {len(header)}")
            continue
        record: dict[str, Any] = {}
        for column in spec.columns:
            cell = raw[header.index(column.name)].strip() if column.name in header else ""
            try:
                record[column.name] = _parse_value(column, cell)
            except ValidationError as exc:
                errors.append(f"row {index}: {exc.message}")
        parsed.append(record)
    if errors:
        raise PartialError(f"{entity} CSV has {len(errors)} bad cell(s): " + "; ".join(errors[:8]))
    return parsed


def _parse_value(column: Column, cell: str) -> Any:
    if cell == "":
        if column.required:
            raise ValidationError(f"{column.name} is required")
        return None
    if column.kind == "int":
        try:
            return int(cell)
        except ValueError:
            raise ValidationError(f"{column.name} must be a whole number: {cell!r}") from None
    if column.kind == "cents":
        return parse_cents(cell, column.name)
    if column.kind == "date":
        return parse_date(cell, column.name).isoformat()
    if column.kind == "bool":
        lowered = cell.lower()
        if lowered in ("true", "1", "yes"):
            return True
        if lowered in ("false", "0", "no"):
            return False
        raise ValidationError(f"{column.name} must be true or false: {cell!r}")
    return cell


def read_csv_file(entity: str, path: str | Path) -> list[dict[str, Any]]:
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise EnvironmentError_(f"cannot read CSV file {path}: {exc}") from exc
    return parse_csv_text(entity, text)


def import_csv(
    db: Database,
    actor: str,
    entity: str,
    path: str | Path,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Import rows through the domain creators, reporting each failure.

    The whole file is one transaction when applying: row failures are
    collected and the good rows commit, with partial success raised as
    :class:`PartialError` after commit (exit 1), never as success.
    A dry run validates against a rolled-back transaction.
    """
    actor = require_actor(actor)
    spec = entity_spec(entity)
    if not spec.importable:
        raise ValidationError(f"{entity} is export-only; it is derived from operations")
    records = read_csv_file(entity, path)
    created: list[str] = []
    failures: list[str] = []
    try:
        with db.write():
            for index, record in enumerate(records, start=2):
                db.execute("SAVEPOINT csv_row")
                try:
                    label = _import_row(db, actor, entity, record)
                except Exception as exc:  # row failures are data, reported below
                    db.execute("ROLLBACK TO csv_row")
                    failures.append(f"row {index}: {exc}")
                else:
                    created.append(label)
                finally:
                    db.execute("RELEASE csv_row")
            if dry_run:
                raise _DryRunRollback
            db.audit(
                actor,
                "data.csv_import",
                "database",
                None,
                {"entity": entity, "created": len(created), "failures": len(failures)},
            )
    except _DryRunRollback:
        pass
    result: dict[str, Any] = {
        "entity": entity,
        "dry_run": dry_run,
        "created": created,
        "failures": failures,
    }
    if failures and not dry_run:
        raise PartialError(
            f"{entity} import partially applied: {len(created)} created,"
            f" {len(failures)} failed: " + "; ".join(failures[:5])
        )
    return result


class _DryRunRollback(Exception):
    """Internal control flow: unwind the import transaction on dry runs."""


def _import_row(db: Database, actor: str, entity: str, record: dict[str, Any]) -> str:
    # Imported here to keep module load order simple; each creator is the
    # same one the CLI calls, so CSV rows obey identical rules.
    from linenloop.contacts import add_contact
    from linenloop.contracts import add_contract, set_contract_line
    from linenloop.customers import add_customer
    from linenloop.items import add_item
    from linenloop.machines import add_machine
    from linenloop.plants import add_plant
    from linenloop.sites import add_site
    from linenloop.vehicles import add_vehicle

    if entity == "customers":
        row = add_customer(
            db,
            actor,
            record["code"],
            record["name"],
            record["kind"],
            email=record["email"] or "",
            phone=record["phone"] or "",
            address=record["address"] or "",
            credit_limit_cents=record["credit_limit"] or 0,
            payment_terms_days=record["payment_terms_days"] or 30,
        )
    elif entity == "items":
        row = add_item(
            db,
            actor,
            record["code"],
            record["name"],
            record["category"],
            record["rental"],
            record["replacement"],
            size_label=record["size_label"] or "",
            fabric=record["fabric"] or "",
            weight_grams=record["weight_grams"] or 0,
            wash_program=record["wash_program"] or "standard",
        )
    elif entity == "plants":
        row = add_plant(
            db,
            actor,
            record["code"],
            record["name"],
            address=record["address"] or "",
            daily_capacity_grams=record["daily_capacity_grams"] or 0,
            make_default=bool(record["is_default"]),
        )
    elif entity == "machines":
        row = add_machine(
            db,
            actor,
            record["code"],
            record["plant_code"],
            record["name"],
            record["kind"],
            record["capacity_grams"],
            programs=record["programs"] or "standard",
        )
    elif entity == "contracts":
        row = add_contract(
            db,
            actor,
            record["code"],
            record["customer_code"],
            record["starts_on"],
            ends_on=record["ends_on"],
            delivery_weekdays=record["delivery_weekdays"] or "mon,wed,fri",
            minimum_charge_cents=record["minimum_charge"] or 0,
            site_code=record["site_code"],
            plant_code=record["plant_code"],
        )
    elif entity == "sites":
        row = add_site(
            db,
            actor,
            record["customer_code"],
            record["code"],
            record["name"],
            address=record["address"] or "",
            access_notes=record["access_notes"] or "",
            window_start=record["window_start"] or "",
            window_end=record["window_end"] or "",
        )
    elif entity == "contacts":
        row = add_contact(
            db,
            actor,
            record["customer_code"],
            record["name"],
            role=record["role"] or "general",
            email=record["email"] or "",
            phone=record["phone"] or "",
            site_code=record["site_code"],
            primary=bool(record["is_primary"]),
        )
        return f"{record['customer_code']}/{record['name']}"
    elif entity == "vehicles":
        row = add_vehicle(
            db,
            actor,
            record["code"],
            record["name"],
            record["capacity_grams"],
            record["capacity_pieces"],
            registration=record["registration"] or "",
        )
    elif entity == "contract_lines":
        set_contract_line(
            db,
            actor,
            record["contract_code"],
            record["item_code"],
            record["par_level"],
            rental_cents=record["rental"],
        )
        return f"{record['contract_code']}/{record['item_code']}"
    else:  # pragma: no cover - importable check above
        raise ValidationError(f"{entity} cannot be imported")
    return str(row["code"])
