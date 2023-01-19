"""Reportable datasets: the curated column allowlist as data.

Column sets are curated, not ``SELECT *`` mirrors: internal foreign
keys that mean nothing to a reader (run_id, machine_id) stay out,
while keys a report legitimately filters on by eye (customer_id,
item_id) stay in as plain numbers. Customer email, phone and address
are intentionally absent -- what is reportable at all is decided
here, in code review, not by whoever writes a definition.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Dataset:
    """One reportable table: its columns and how they may be used.

    ``columns`` maps column name to ``(type, label)`` where type is one
    of :data:`COLUMN_TYPES`. ``measures`` are the number columns that
    may be aggregated; ``dimensions`` are the columns that may be
    grouped by. A column in neither list is still selectable in a plain
    listing and filterable, it just cannot be grouped or aggregated.
    ``default_sort`` is a ``(column, direction)`` pair from the same
    allowlists, used when a definition names no sort of its own.
    """

    key: str
    table: str
    label: str
    columns: dict[str, tuple[str, str]]
    measures: tuple[str, ...]
    dimensions: tuple[str, ...]
    default_sort: tuple[str, str]


def make_dataset(
    key: str,
    table: str,
    label: str,
    columns: tuple[tuple[str, str, str], ...],
    measures: tuple[str, ...],
    dimensions: tuple[str, ...],
    default_sort: tuple[str, str],
) -> Dataset:
    return Dataset(
        key=key,
        table=table,
        label=label,
        columns={name: (kind, text) for name, kind, text in columns},
        measures=measures,
        dimensions=dimensions,
        default_sort=default_sort,
    )


# Column sets are curated, not ``SELECT *`` mirrors: internal foreign
# keys that mean nothing to a reader (run_id, machine_id) stay out,
# while the keys a report legitimately joins or filters on by eye
# (customer_id, item_id) stay in as plain numbers.
DATASETS: dict[str, Dataset] = {
    ds.key: ds
    for ds in (
        make_dataset(
            "customers",
            "customers",
            "Customers",
            (
                ("id", "number", "ID"),
                ("code", "text", "Customer code"),
                ("name", "text", "Name"),
                ("kind", "text", "Kind"),
                ("status", "text", "Status"),
                ("credit_limit_cents", "number", "Credit limit (cents)"),
                ("payment_terms_days", "number", "Payment terms (days)"),
                ("created_at", "date", "Created"),
            ),
            ("credit_limit_cents", "payment_terms_days"),
            ("kind", "status"),
            ("code", "asc"),
        ),
        make_dataset(
            "items",
            "items",
            "Items",
            (
                ("id", "number", "ID"),
                ("code", "text", "Item code"),
                ("name", "text", "Name"),
                ("category", "text", "Category"),
                ("size_label", "text", "Size"),
                ("fabric", "text", "Fabric"),
                ("weight_grams", "number", "Weight (grams)"),
                ("rental_cents", "number", "Rental (cents)"),
                ("replacement_cents", "number", "Replacement (cents)"),
                ("wash_program", "text", "Wash programme"),
                ("status", "text", "Status"),
                ("created_at", "date", "Created"),
            ),
            ("weight_grams", "rental_cents", "replacement_cents"),
            ("category", "wash_program", "status", "fabric"),
            ("code", "asc"),
        ),
        make_dataset(
            "contracts",
            "contracts",
            "Contracts",
            (
                ("id", "number", "ID"),
                ("code", "text", "Contract code"),
                ("customer_id", "number", "Customer ID"),
                ("starts_on", "date", "Starts"),
                ("ends_on", "date", "Ends"),
                ("status", "text", "Status"),
                ("delivery_weekdays", "text", "Delivery weekdays"),
                ("minimum_charge_cents", "number", "Minimum charge (cents)"),
                ("created_at", "date", "Created"),
            ),
            ("minimum_charge_cents",),
            ("status", "customer_id"),
            ("code", "asc"),
        ),
        make_dataset(
            "deliveries",
            "deliveries",
            "Deliveries",
            (
                ("id", "number", "ID"),
                ("code", "text", "Delivery code"),
                ("contract_id", "number", "Contract ID"),
                ("scheduled_on", "date", "Scheduled"),
                ("route_name", "text", "Route"),
                ("driver", "text", "Driver"),
                ("status", "text", "Status"),
                ("created_at", "date", "Created"),
            ),
            (),
            ("status", "route_name", "driver", "contract_id"),
            ("scheduled_on", "desc"),
        ),
        make_dataset(
            "delivery_lines",
            "delivery_lines",
            "Delivery lines",
            (
                ("delivery_id", "number", "Delivery ID"),
                ("item_id", "number", "Item ID"),
                ("kind", "text", "Kind"),
                ("quantity_planned", "number", "Planned"),
                ("quantity_actual", "number", "Actual"),
                ("quantity_damaged", "number", "Damaged"),
            ),
            ("quantity_planned", "quantity_actual", "quantity_damaged"),
            ("kind", "item_id", "delivery_id"),
            ("delivery_id", "asc"),
        ),
        make_dataset(
            "invoices",
            "invoices",
            "Invoices",
            (
                ("id", "number", "ID"),
                ("code", "text", "Invoice code"),
                ("customer_id", "number", "Customer ID"),
                ("period_start", "date", "Period start"),
                ("period_end", "date", "Period end"),
                ("status", "text", "Status"),
                ("subtotal_cents", "number", "Subtotal (cents)"),
                ("tax_cents", "number", "Tax (cents)"),
                ("total_cents", "number", "Total (cents)"),
                ("issued_on", "date", "Issued"),
                ("due_on", "date", "Due"),
                ("created_at", "date", "Created"),
            ),
            ("subtotal_cents", "tax_cents", "total_cents"),
            ("status", "customer_id"),
            ("period_start", "desc"),
        ),
        make_dataset(
            "charges",
            "charges",
            "Charges",
            (
                ("id", "number", "ID"),
                ("code", "text", "Charge code"),
                ("customer_id", "number", "Customer ID"),
                ("item_id", "number", "Item ID"),
                ("kind", "text", "Kind"),
                ("quantity", "number", "Quantity"),
                ("unit_cents", "number", "Unit (cents)"),
                ("amount_cents", "number", "Amount (cents)"),
                ("status", "text", "Status"),
                ("incurred_on", "date", "Incurred"),
                ("created_at", "date", "Created"),
            ),
            ("quantity", "unit_cents", "amount_cents"),
            ("kind", "status", "customer_id", "item_id"),
            ("incurred_on", "desc"),
        ),
        make_dataset(
            "stock",
            "stock_balances",
            "Stock balances",
            (
                ("item_id", "number", "Item ID"),
                ("location", "text", "Location"),
                ("customer_id", "number", "Customer ID"),
                ("plant_id", "number", "Plant ID"),
                ("quantity", "number", "Quantity"),
            ),
            ("quantity",),
            ("location", "item_id", "customer_id", "plant_id"),
            ("location", "asc"),
        ),
        make_dataset(
            "wash_batches",
            "wash_batches",
            "Wash batches",
            (
                ("id", "number", "ID"),
                ("code", "text", "Batch code"),
                ("program", "text", "Programme"),
                ("machine", "text", "Machine"),
                ("capacity_grams", "number", "Capacity (grams)"),
                ("status", "text", "Status"),
                ("created_at", "date", "Created"),
                ("finished_at", "date", "Finished"),
            ),
            ("capacity_grams",),
            ("program", "status", "machine"),
            ("created_at", "desc"),
        ),
        make_dataset(
            "pieces",
            "pieces",
            "Pieces",
            (
                ("id", "number", "ID"),
                ("tag", "text", "Tag"),
                ("tag_kind", "text", "Tag kind"),
                ("item_id", "number", "Item ID"),
                ("status", "text", "Status"),
                ("plant_id", "number", "Plant ID"),
                ("customer_id", "number", "Customer ID"),
                ("commissioned_on", "date", "Commissioned"),
                ("wash_count", "number", "Wash count"),
                ("last_location", "text", "Last location"),
                ("retired_on", "date", "Retired"),
                ("created_at", "date", "Created"),
            ),
            ("wash_count",),
            ("status", "tag_kind", "item_id", "plant_id", "customer_id"),
            ("tag", "asc"),
        ),
        make_dataset(
            "purchase_orders",
            "purchase_orders",
            "Purchase orders",
            (
                ("id", "number", "ID"),
                ("code", "text", "Order code"),
                ("supplier_id", "number", "Supplier ID"),
                ("plant_id", "number", "Plant ID"),
                ("status", "text", "Status"),
                ("ordered_on", "date", "Ordered"),
                ("expected_on", "date", "Expected"),
                ("created_by", "text", "Created by"),
                ("approved_by", "text", "Approved by"),
                ("created_at", "date", "Created"),
            ),
            (),
            ("status", "supplier_id", "plant_id", "created_by"),
            ("created_at", "desc"),
        ),
        make_dataset(
            "cases",
            "cases",
            "Cases",
            (
                ("id", "number", "ID"),
                ("code", "text", "Case code"),
                ("customer_id", "number", "Customer ID"),
                ("kind", "text", "Kind"),
                ("severity", "text", "Severity"),
                ("subject", "text", "Subject"),
                ("status", "text", "Status"),
                ("assignee", "text", "Assignee"),
                ("opened_at", "date", "Opened"),
                ("resolution_due", "date", "Resolution due"),
                ("resolved_at", "date", "Resolved"),
                ("closed_at", "date", "Closed"),
                ("created_at", "date", "Created"),
            ),
            (),
            ("kind", "severity", "status", "assignee", "customer_id"),
            ("opened_at", "desc"),
        ),
        make_dataset(
            "audit",
            "audit_log",
            "Audit log",
            (
                ("id", "number", "ID"),
                ("actor", "text", "Actor"),
                ("action", "text", "Action"),
                ("entity", "text", "Entity"),
                ("entity_id", "number", "Entity ID"),
                ("detail", "text", "Detail"),
                ("created_at", "date", "Created"),
            ),
            (),
            ("actor", "action", "entity"),
            ("id", "desc"),
        ),
    )
}
