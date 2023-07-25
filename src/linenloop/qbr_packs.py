"""QBR pack rendering and storage, following documents conventions.

Text packs use the generated-documents layout language -- title
underlined with ``=``, a customer block, labelled sections, money as
decimal amounts via :func:`linenloop.money.format_cents` -- and JSON
packs are sorted-key dumps, so a pack diffs cleanly quarter to
quarter. Stored packs carry a SHA-256 content hash exactly like
generated documents; one pack per customer, quarter and format, so
regenerating a quarter is a deliberate new code in the other format
or a refused duplicate, never a silent overwrite of what the
customer saw.
"""

from __future__ import annotations

import json
from typing import Any

from linenloop import validation as v
from linenloop.customers import get_customer
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.documents import content_hash
from linenloop.errors import ConflictError
from linenloop.money import format_cents
from linenloop.qbr import assemble_qbr
from linenloop.records import ensure_new_code, fetch_by_code

PACK_FORMATS = ("text", "json")


def _money(cents: Any) -> str:
    return format_cents(int(cents))


def _bps(value: Any) -> str:
    return "-" if value is None else f"{int(value) / 100:.1f}%"


def render_qbr_text(pack: dict[str, Any]) -> str:
    customer = pack["customer"]
    service, quality, financial = pack["service"], pack["quality"], pack["financial"]
    out: list[str] = [str(pack["title"]), "=" * len(str(pack["title"])), ""]
    out.append(f"Customer: {customer['name']} ({customer['code']}, {customer['kind']})")
    if customer.get("address"):
        out.append(f"Address: {customer['address']}")
    if customer.get("email"):
        out.append(f"Email: {customer['email']}")
    out.append(f"Quarter: {pack['quarter']} ({pack['period_start']} to {pack['period_end']})")
    out += [
        "",
        "Service:",
        f"  Deliveries: {service['deliveries']} (on time {service['on_time']},"
        f" in full {service['in_full']})",
        f"  OTIF: {_bps(service['otif_bps'])}"
        f" (prior quarter {_bps(pack['prior_quarter']['otif_bps'])})",
        f"  Fill rate: {_bps(service['fill_rate_bps'])}"
        f" ({service['delivered_pieces']} of {service['planned_pieces']} pieces)",
        "",
        "Quality:",
        f"  Cases opened: {quality['cases_opened']}, resolved: {quality['cases_resolved']},"
        f" still open: {quality['cases_still_open']}",
    ]
    for row in quality["by_kind_severity"]:
        out.append(
            f"  {row['kind']} ({row['severity']}): {row['cases']} case(s),"
            f" {row['resolved']} resolved"
        )
    out += [
        "",
        "Financial:",
        f"  Invoiced: {_money(financial['invoiced_cents'])}"
        f" plus tax {_money(financial['tax_cents'])}",
        f"  Credits: {_money(financial['credits_cents'])}"
        f" (service credits {_money(financial['service_credits_cents'])})",
        f"  Net revenue: {_money(financial['net_revenue_cents'])}"
        f" (prior quarter {_money(pack['prior_quarter']['net_revenue_cents'])})",
        f"  Collected: {_money(financial['collected_cents'])}",
        f"  Outstanding: {_money(financial['outstanding_cents'])}"
        f", overdue {_money(financial['overdue_cents'])}",
    ]
    profit = pack["profitability"]
    if profit:
        out.append(
            f"  Contribution: {_money(profit['contribution_cents'])}"
            f" ({profit['contribution_percent']}%)"
        )
    out += ["", "Usage:"]
    if pack["usage"]["pieces_by_category"]:
        for entry in pack["usage"]["pieces_by_category"]:
            out.append(f"  {entry['category']}: {entry['pieces']} pieces")
    else:
        out.append("  (no delivered pieces this quarter)")
    out += ["", "Health and risk:"]
    health = pack["health"]
    out.append(
        f"  Health: {health['score']}/100 ({health['band']}, snapshot {health['snapshot_code']})"
        if health
        else "  Health: no snapshot taken yet"
    )
    churn = pack["churn"]
    out.append(f"  Churn risk: {churn['band']} ({churn['points']} points)")
    for factor in churn["factors"]:
        out.append(f"    - {factor['reason']} (+{factor['points']})")
    gaps = pack["whitespace"]["gaps"]
    out += ["", "Growth whitespace:"]
    if gaps:
        for gap in gaps:
            out.append(
                f"  {gap['category']} ({gap['kind'].replace('_', '-')}):"
                f" {gap['peer_adoption_bps'] / 100:.0f}% peer adoption,"
                f" estimated {_money(gap['estimated_monthly_cents'])}/month"
            )
    else:
        out.append("  (no peer-backed gaps at the current threshold)")
    out += ["", "Actions:"]
    for action in pack["actions"]:
        out.append(f"  - {action['action']} -- because {action['because']}")
    return "\n".join(out) + "\n"


def render_qbr_json(pack: dict[str, Any]) -> str:
    return json.dumps(pack, indent=2, sort_keys=True, default=str) + "\n"


def preview_qbr(
    db: Database, customer_code: str, quarter: str, format: str = "text"
) -> dict[str, Any]:
    """Assemble and render without storing; the rehearsal before the room."""
    format = v.require_choice(format, PACK_FORMATS, "pack format")
    pack = assemble_qbr(db, customer_code, quarter)
    content = render_qbr_text(pack) if format == "text" else render_qbr_json(pack)
    return {
        "customer_code": customer_code,
        "quarter": pack["quarter"],
        "format": format,
        "title": pack["title"],
        "content": content,
        "content_hash": content_hash(content),
        "stored": False,
    }


@mutation
def generate_qbr(
    db: Database, actor: str, code: str, customer_code: str, quarter: str, format: str = "text"
) -> Row:
    code = v.require_code(code, "pack code")
    ensure_new_code(db, "qbr_packs", code, "QBR pack")
    format = v.require_choice(format, PACK_FORMATS, "pack format")
    pack = assemble_qbr(db, customer_code, quarter)
    customer = get_customer(db, customer_code)
    existing = db.query_one(
        "SELECT code FROM qbr_packs WHERE customer_id = ? AND quarter = ? AND format = ?",
        (customer["id"], pack["quarter"], format),
    )
    if existing:
        raise ConflictError(
            f"{customer_code} already has a {format} QBR pack for {pack['quarter']}:"
            f" {existing['code']}"
        )
    content = render_qbr_text(pack) if format == "text" else render_qbr_json(pack)
    summary = {
        "otif_bps": pack["service"]["otif_bps"],
        "deliveries": pack["service"]["deliveries"],
        "cases_opened": pack["quality"]["cases_opened"],
        "net_revenue_cents": pack["financial"]["net_revenue_cents"],
        "health_score": pack["health"]["score"] if pack["health"] else None,
        "churn_band": pack["churn"]["band"],
        "churn_points": pack["churn"]["points"],
        "whitespace_monthly_cents": pack["whitespace"]["total_estimated_monthly_cents"],
        "actions": len(pack["actions"]),
    }
    cursor = db.execute(
        "INSERT INTO qbr_packs"
        " (code, customer_id, quarter, period_start, period_end, format, title, content,"
        "  content_hash, summary, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            customer["id"],
            pack["quarter"],
            pack["period_start"],
            pack["period_end"],
            format,
            pack["title"],
            content,
            content_hash(content),
            json.dumps(summary, sort_keys=True),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "qbr.generate",
        "qbr_pack",
        int(cursor.lastrowid or 0),
        {"code": code, "customer": customer_code, "quarter": pack["quarter"], "format": format},
    )
    return get_pack(db, code)


def get_pack(db: Database, code: str) -> Row:
    row = fetch_by_code(
        db,
        "SELECT q.*, cu.code AS customer_code FROM qbr_packs q"
        " JOIN customers cu ON cu.id = q.customer_id WHERE q.code = ?",
        code,
        "QBR pack",
        "pack code",
    )
    row["summary"] = json.loads(str(row["summary"]))
    row["hash_valid"] = content_hash(str(row["content"])) == row["content_hash"]
    return row


def list_packs(
    db: Database, customer_code: str | None = None, quarter: str | None = None, limit: int = 500
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    return db.query(
        "SELECT q.id, q.code, q.quarter, q.period_start, q.period_end, q.format, q.title,"
        " q.content_hash, q.created_at, cu.code AS customer_code FROM qbr_packs q"
        " JOIN customers cu ON cu.id = q.customer_id"
        " WHERE (? IS NULL OR cu.code = ?) AND (? IS NULL OR q.quarter = ?)"
        " ORDER BY q.quarter DESC, q.id DESC LIMIT ?",
        (customer_code, customer_code, quarter, quarter, limit),
    )


@mutation
def generate_all(
    db: Database,
    actor: str,
    code_prefix: str,
    quarter: str,
    format: str = "text",
    kind: str | None = None,
) -> dict[str, Any]:
    """Generate a quarter's pack for every active customer.

    Customers who already have a pack for the quarter and format are
    skipped and named: the pack they saw is never regenerated under
    them by a fleet run.
    """
    from linenloop.customers import CUSTOMER_KINDS
    from linenloop.success_common import parse_quarter

    prefix = v.require_code(code_prefix, "code prefix")
    format = v.require_choice(format, PACK_FORMATS, "pack format")
    label, _start, _end = parse_quarter(quarter)
    if kind is not None:
        kind = v.require_choice(kind, CUSTOMER_KINDS, "customer kind")
    customers = db.query(
        "SELECT cu.code FROM customers cu WHERE cu.status = 'active'"
        " AND (? IS NULL OR cu.kind = ?) ORDER BY cu.code",
        (kind, kind),
    )
    generated: list[str] = []
    skipped: list[str] = []
    for customer in customers:
        code = f"{prefix}-{customer['code']}"
        existing = db.query_one(
            "SELECT q.id FROM qbr_packs q JOIN customers cu ON cu.id = q.customer_id"
            " WHERE cu.code = ? AND q.quarter = ? AND q.format = ?",
            (customer["code"], label, format),
        )
        if existing or db.query_one("SELECT id FROM qbr_packs WHERE code = ?", (code,)):
            skipped.append(str(customer["code"]))
            continue
        generate_qbr(db, actor, code, str(customer["code"]), label, format)
        generated.append(str(customer["code"]))
    return {"quarter": label, "format": format, "generated": generated, "skipped": skipped}
