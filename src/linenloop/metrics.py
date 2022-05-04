"""Operational metrics in Prometheus text exposition format.

``linenloop metrics`` prints gauges a Prometheus scraper (or any text
collector) can ingest: stock by pool, open invoice balances, wash and
repair backlogs, machines down, open transfers, audit volume. The
values are read from the database at scrape time -- a CLI has no
long-lived process to instrument, so the database is the registry.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from linenloop.db import Database


@dataclass
class Metric:
    name: str
    help_text: str
    samples: list[tuple[dict[str, str], float]] = field(default_factory=list)


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def render_metrics(metrics: list[Metric]) -> str:
    lines: list[str] = []
    for metric in metrics:
        lines.append(f"# HELP {metric.name} {metric.help_text}")
        lines.append(f"# TYPE {metric.name} gauge")
        for labels, value in metric.samples:
            rendered = ",".join(f'{key}="{_escape(val)}"' for key, val in sorted(labels.items()))
            suffix = f"{{{rendered}}}" if rendered else ""
            number = str(int(value)) if float(value).is_integer() else repr(value)
            lines.append(f"{metric.name}{suffix} {number}")
    return "\n".join(lines) + "\n"


def _grouped(db: Database, sql: str) -> list[tuple[dict[str, str], float]]:
    samples: list[tuple[dict[str, str], float]] = []
    for row in db.query(sql):
        labels = {key: str(row[key]) for key in row if key != "value"}
        samples.append((labels, float(row["value"] or 0)))
    return samples


def collect_metrics(db: Database) -> list[Metric]:
    schema = db.query_one("SELECT version FROM schema_version")
    return [
        Metric(
            "linenloop_schema_version",
            "Database schema version",
            [({}, float(schema["version"]) if schema else 0)],
        ),
        Metric(
            "linenloop_stock_pieces",
            "Pieces held by stock pool location",
            _grouped(
                db,
                "SELECT location, COALESCE(SUM(quantity), 0) AS value"
                " FROM stock_balances GROUP BY location ORDER BY location",
            ),
        ),
        Metric(
            "linenloop_invoices",
            "Invoices by status",
            _grouped(
                db,
                "SELECT status, COUNT(*) AS value FROM invoices GROUP BY status ORDER BY status",
            ),
        ),
        Metric(
            "linenloop_invoice_balance_cents",
            "Open invoice balance in cents by status",
            _grouped(
                db,
                "SELECT inv.status AS status,"
                " COALESCE(SUM(inv.total_cents"
                "   - COALESCE((SELECT SUM(amount_cents) FROM payments p"
                "               WHERE p.invoice_id = inv.id), 0)"
                "   - COALESCE((SELECT SUM(amount_cents) FROM credit_notes cn"
                "               WHERE cn.invoice_id = inv.id AND cn.status = 'issued'), 0)"
                " ), 0) AS value"
                " FROM invoices inv WHERE inv.status IN ('issued', 'overdue')"
                " GROUP BY inv.status ORDER BY inv.status",
            ),
        ),
        Metric(
            "linenloop_wash_batches",
            "Wash batches by status",
            _grouped(
                db,
                "SELECT status, COUNT(*) AS value FROM wash_batches"
                " GROUP BY status ORDER BY status",
            ),
        ),
        Metric(
            "linenloop_repair_orders",
            "Repair orders by status",
            _grouped(
                db,
                "SELECT status, COUNT(*) AS value FROM repair_orders"
                " GROUP BY status ORDER BY status",
            ),
        ),
        Metric(
            "linenloop_open_transfers",
            "Inter-plant transfers not yet settled",
            _grouped(
                db,
                "SELECT status, COUNT(*) AS value FROM transfers"
                " WHERE status IN ('planned', 'in_transit', 'partially_received')"
                " GROUP BY status ORDER BY status",
            ),
        ),
        Metric(
            "linenloop_machines_down",
            "Machines with open downtime",
            [
                (
                    {},
                    float(
                        _scalar(
                            db,
                            "SELECT COUNT(DISTINCT machine_id) AS value FROM maintenance_events"
                            " WHERE kind = 'downtime' AND ended_at IS NULL",
                        )
                    ),
                )
            ],
        ),
        Metric(
            "linenloop_audit_events",
            "Audit events recorded",
            [({}, float(_scalar(db, "SELECT COUNT(*) AS value FROM audit_log")))],
        ),
        Metric(
            "linenloop_error_events_open",
            "Unresolved internal error events",
            [
                (
                    {},
                    float(
                        _scalar(
                            db,
                            "SELECT COUNT(*) AS value FROM error_events WHERE status = 'open'",
                        )
                    ),
                )
            ],
        ),
    ]


def _scalar(db: Database, sql: str) -> int:
    row = db.query_one(sql)
    return int(row["value"] or 0) if row else 0


def metrics_text(db: Database) -> str:
    return render_metrics(collect_metrics(db))
