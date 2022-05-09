"""CSV entity specifications: columns and export queries per entity.

Declarations only, like the export table specs: this grows with every
entity while the import/export mechanics in
:mod:`linenloop.csv_interchange` do not.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Column:
    name: str
    kind: str = "text"  # text | int | cents | date | bool
    required: bool = False
    default: str = ""


@dataclass(frozen=True)
class EntitySpec:
    name: str
    columns: tuple[Column, ...]
    export_sql: str
    importable: bool = True

    @property
    def header(self) -> list[str]:
        return [column.name for column in self.columns]


def _cols(*specs: str) -> tuple[Column, ...]:
    columns: list[Column] = []
    for spec in specs:
        parts = spec.split(":")
        name = parts[0]
        kind = parts[1] if len(parts) > 1 else "text"
        required = len(parts) > 2 and parts[2] == "required"
        columns.append(Column(name, kind, required))
    return tuple(columns)


ENTITIES: dict[str, EntitySpec] = {
    "customers": EntitySpec(
        "customers",
        _cols(
            "code:text:required",
            "name:text:required",
            "kind:text:required",
            "email",
            "phone",
            "address",
            "status",
            "credit_limit:cents",
            "payment_terms_days:int",
        ),
        "SELECT code, name, kind, email, phone, address, status,"
        " credit_limit_cents AS credit_limit, payment_terms_days"
        " FROM customers ORDER BY code",
    ),
    "items": EntitySpec(
        "items",
        _cols(
            "code:text:required",
            "name:text:required",
            "category:text:required",
            "size_label",
            "fabric",
            "weight_grams:int",
            "rental:cents:required",
            "replacement:cents:required",
            "wash_program",
            "status",
        ),
        "SELECT code, name, category, size_label, fabric, weight_grams,"
        " rental_cents AS rental, replacement_cents AS replacement,"
        " wash_program, status FROM items ORDER BY code",
    ),
    "plants": EntitySpec(
        "plants",
        _cols(
            "code:text:required",
            "name:text:required",
            "address",
            "daily_capacity_grams:int",
            "is_default:bool",
            "status",
        ),
        "SELECT code, name, address, daily_capacity_grams, is_default, status"
        " FROM plants ORDER BY code",
    ),
    "machines": EntitySpec(
        "machines",
        _cols(
            "code:text:required",
            "plant_code:text:required",
            "name:text:required",
            "kind:text:required",
            "capacity_grams:int:required",
            "programs",
            "status",
        ),
        "SELECT m.code, p.code AS plant_code, m.name, m.kind, m.capacity_grams,"
        " m.programs, m.status FROM machines m JOIN plants p ON p.id = m.plant_id"
        " ORDER BY m.code",
    ),
    "contracts": EntitySpec(
        "contracts",
        _cols(
            "code:text:required",
            "customer_code:text:required",
            "starts_on:date:required",
            "ends_on:date",
            "delivery_weekdays",
            "minimum_charge:cents",
            "site_code",
            "plant_code",
            "status",
        ),
        "SELECT c.code, cu.code AS customer_code, c.starts_on, c.ends_on,"
        " c.delivery_weekdays, c.minimum_charge_cents AS minimum_charge,"
        " s.code AS site_code, p.code AS plant_code, c.status"
        " FROM contracts c JOIN customers cu ON cu.id = c.customer_id"
        " LEFT JOIN customer_sites s ON s.id = c.site_id"
        " LEFT JOIN plants p ON p.id = c.plant_id ORDER BY c.code",
    ),
    "contract_lines": EntitySpec(
        "contract_lines",
        _cols(
            "contract_code:text:required",
            "item_code:text:required",
            "par_level:int:required",
            "rental:cents",
        ),
        "SELECT c.code AS contract_code, i.code AS item_code, cl.par_level,"
        " cl.rental_cents AS rental FROM contract_lines cl"
        " JOIN contracts c ON c.id = cl.contract_id"
        " JOIN items i ON i.id = cl.item_id ORDER BY c.code, i.code",
    ),
    "stock": EntitySpec(
        "stock",
        _cols("item_code", "location", "customer_code", "plant_code", "quantity:int"),
        "SELECT i.code AS item_code, b.location, cu.code AS customer_code,"
        " p.code AS plant_code, b.quantity FROM stock_balances b"
        " JOIN items i ON i.id = b.item_id"
        " LEFT JOIN customers cu ON cu.id = b.customer_id AND b.customer_id != 0"
        " LEFT JOIN plants p ON p.id = b.plant_id AND b.plant_id != 0"
        " WHERE b.quantity != 0 ORDER BY i.code, b.location",
        importable=False,
    ),
    "deliveries": EntitySpec(
        "deliveries",
        _cols(
            "code",
            "contract_code",
            "customer_code",
            "plant_code",
            "scheduled_on:date",
            "status",
            "driver",
        ),
        "SELECT d.code, c.code AS contract_code, cu.code AS customer_code,"
        " p.code AS plant_code, d.scheduled_on, d.status, d.driver"
        " FROM deliveries d JOIN contracts c ON c.id = d.contract_id"
        " JOIN customers cu ON cu.id = c.customer_id"
        " LEFT JOIN plants p ON p.id = d.plant_id"
        " ORDER BY d.scheduled_on, d.code",
        importable=False,
    ),
    "invoices": EntitySpec(
        "invoices",
        _cols(
            "code",
            "customer_code",
            "period_start:date",
            "period_end:date",
            "status",
            "subtotal:cents",
            "tax:cents",
            "total:cents",
            "issued_on:date",
            "due_on:date",
        ),
        "SELECT inv.code, cu.code AS customer_code, inv.period_start,"
        " inv.period_end, inv.status, inv.subtotal_cents AS subtotal,"
        " inv.tax_cents AS tax, inv.total_cents AS total, inv.issued_on, inv.due_on"
        " FROM invoices inv JOIN customers cu ON cu.id = inv.customer_id"
        " ORDER BY inv.code",
        importable=False,
    ),
    "sites": EntitySpec(
        "sites",
        _cols(
            "customer_code:text:required",
            "code:text:required",
            "name:text:required",
            "address",
            "access_notes",
            "window_start",
            "window_end",
            "status",
        ),
        "SELECT cu.code AS customer_code, s.code, s.name, s.address,"
        " s.access_notes, s.window_start, s.window_end, s.status"
        " FROM customer_sites s JOIN customers cu ON cu.id = s.customer_id"
        " ORDER BY cu.code, s.code",
    ),
    "contacts": EntitySpec(
        "contacts",
        _cols(
            "customer_code:text:required",
            "name:text:required",
            "role",
            "email",
            "phone",
            "site_code",
            "is_primary:bool",
            "status",
        ),
        "SELECT cu.code AS customer_code, ct.name, ct.role, ct.email,"
        " ct.phone, s.code AS site_code, ct.is_primary, ct.status"
        " FROM contacts ct JOIN customers cu ON cu.id = ct.customer_id"
        " LEFT JOIN customer_sites s ON s.id = ct.site_id"
        " ORDER BY cu.code, ct.name",
    ),
    "vehicles": EntitySpec(
        "vehicles",
        _cols(
            "code:text:required",
            "name:text:required",
            "registration",
            "capacity_grams:int:required",
            "capacity_pieces:int:required",
            "status",
        ),
        "SELECT code, name, registration, capacity_grams, capacity_pieces, status"
        " FROM vehicles ORDER BY code",
    ),
}
