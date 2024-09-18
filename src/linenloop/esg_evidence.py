"""Audit-ready evidence packs: hashed manifests over underlying records.

A pack pins exactly which records a report rests on -- batch
metering in its boundary, the factors and scope mappings behind
its lines, the lines themselves, plus generated documents,
compliance evidence and disposals dated in the period -- each item
SHA-256 hashed over the record's canonical form. Sealing freezes
the manifest; verifying recomputes hashes from current records and
names drift. Gaps block sealing unless a waiver reason is recorded.
"""

from __future__ import annotations

from typing import Any

from linenloop import esg_common as ec
from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.documents import content_hash
from linenloop.errors import ConflictError, StateError
from linenloop.esg_definitions import get_definition
from linenloop.esg_reports import get_report

_SELECT = (
    "SELECT x.*, r.code AS report_code FROM esg_evidence_packs x"
    " JOIN esg_reports r ON r.id = x.report_id"
)
STATUSES = ("open", "sealed")


def _shape(row: Row) -> Row:
    row["gap_list"] = [gap for gap in str(row["gaps"]).split("; ") if gap]
    row["is_complete"] = bool(int(row["complete"]))
    return row


def get_pack(db: Database, code: str) -> Row:
    return _shape(ec.get_row(db, _SELECT, code, "evidence pack"))


def list_packs(
    db: Database, report_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, STATUSES)
    rows = ec.list_rows(
        db, _SELECT, "x.code", limit, ("r.code", report_code), ("x.status", cleaned)
    )
    return [_shape(row) for row in rows]


def pack_items(db: Database, code: str) -> list[Row]:
    pack = get_pack(db, code)
    return db.query(
        "SELECT kind, reference_id, reference_code, sha256, detail"
        " FROM esg_evidence_items WHERE pack_id = ? ORDER BY kind, reference_id",
        (pack["id"],),
    )


def _source_rows(db: Database, report: Row) -> list[dict[str, Any]]:
    """Every underlying record for the report, as manifest entries.

    One spec per source table; generated documents are separate
    because their content is hashed, not stored in manifest fields.
    """
    definition = get_definition(db, str(report["definition_code"]))
    plant_id = definition["plant_id"]
    start, end = str(report["period_start"]), str(report["period_end"])
    kinds = {
        str(row["utility_kind"])
        for row in db.query(
            "SELECT DISTINCT utility_kind FROM esg_report_lines WHERE report_id = ?",
            (report["id"],),
        )
    }
    specs: list[tuple[str, str, tuple[object, ...], str, str]] = [
        (
            "batch_metering",
            "SELECT bm.id, b.code AS batch_code, bm.kind, bm.quantity_milli, bm.source,"
            " substr(b.finished_at, 1, 10) AS finished_on FROM batch_metering bm"
            " JOIN wash_batches b ON b.id = bm.batch_id"
            " WHERE substr(b.finished_at, 1, 10) BETWEEN ? AND ?"
            " AND (? IS NULL OR b.plant_id = ?) ORDER BY bm.id",
            (start, end, plant_id, plant_id),
            "batch_code",
            "{kind} {quantity_milli} milli-units ({source})",
        ),
        (
            "esg_report_line",
            "SELECT * FROM esg_report_lines WHERE report_id = ? ORDER BY id",
            (report["id"],),
            "",
            "scope {scope} {utility_kind} {grams_milli} milli-grams",
        ),
        (
            "compliance_evidence",
            "SELECT id, code, filename, sha256, size_bytes, captured_on"
            " FROM compliance_evidence WHERE captured_on BETWEEN ? AND ? ORDER BY id",
            (start, end),
            "code",
            "{filename}",
        ),
        (
            "textile_disposal",
            "SELECT id, code, item_id, quantity, weight_grams, route, disposed_on"
            " FROM textile_disposals WHERE disposed_on BETWEEN ? AND ? ORDER BY id",
            (start, end),
            "code",
            "{route} {weight_grams} g",
        ),
    ]
    entries: list[dict[str, Any]] = []

    def add(kind: str, row: Row, ref_code: str, fields: dict[str, Any], detail: str) -> None:
        entries.append(
            {
                "kind": kind,
                "reference_id": int(row["id"]),
                "reference_code": ref_code,
                "sha256": ec.canonical_hash(fields),
                "detail": detail,
                "_fields": fields,
            }
        )

    for kind, sql, params, code_field, detail in specs:
        for row in db.query(sql, params):
            ref_code = str(row[code_field]) if code_field else str(report["code"])
            add(kind, row, ref_code, dict(row), detail.format(**row))
    for kind, table, detail in (
        (
            "emission_factor",
            "emission_factors",
            "{grams_co2e_per_unit} g/unit from {effective_from}",
        ),
        (
            "esg_scope_mapping",
            "esg_scope_mappings",
            "scope {scope} {category} from {effective_from}",
        ),
    ):
        for row in db.query(f"SELECT * FROM {table} ORDER BY id"):  # noqa: S608
            if str(row["utility_kind"]) in kinds and str(row["effective_from"]) <= end:
                add(kind, row, str(row["utility_kind"]), dict(row), detail.format(**row))
    for row in db.query(
        "SELECT id, code, kind, entity_code, format, content, content_hash"
        " FROM generated_documents WHERE substr(created_at, 1, 10) BETWEEN ? AND ?"
        " ORDER BY id",
        (start, end),
    ):
        fields = {key: row[key] for key in row if key != "content"}
        fields["content_sha256"] = content_hash(str(row["content"]))
        add("generated_document", row, str(row["code"]), fields, str(row["kind"]))
    return entries


def _gaps(db: Database, report: Row, entries: list[dict[str, Any]]) -> list[str]:
    gaps: list[str] = []
    if report["unfactored"]:
        gaps.append(f"unfactored kinds: {','.join(report['unfactored'])}")
    if int(report["uncategorised_grams_milli"]) > 0:
        gaps.append("uncategorised emissions present")
    if not any(entry["kind"] == "batch_metering" for entry in entries):
        gaps.append("no batch metering in boundary")
    for entry in entries:
        fields = entry["_fields"]
        if (
            entry["kind"] == "generated_document"
            and fields["content_sha256"] != fields["content_hash"]
        ):
            gaps.append(f"generated document {entry['reference_code']} hash mismatch")
    return gaps


def _manifest_hash(entries: list[dict[str, Any]]) -> str:
    items = [
        [e["kind"], e["reference_id"], e["sha256"]]
        for e in sorted(entries, key=lambda e: (e["kind"], e["reference_id"]))
    ]
    return ec.canonical_hash({"items": items})


@mutation
def create_pack(db: Database, actor: str, code: str, report_code: str) -> Row:
    code = v.require_code(code, "evidence pack code")
    report = get_report(db, report_code)
    if report["status"] == "superseded":
        raise StateError(f"ESG report {report_code} is superseded; pack its successor")
    entries = _source_rows(db, report)
    gaps = _gaps(db, report, entries)
    pack_id = ec.create_row(
        db,
        actor,
        "esg_evidence_packs",
        "esg_evidence_pack",
        "evidence pack",
        {
            "code": code,
            "report_id": int(report["id"]),
            "status": "open",
            "manifest_hash": _manifest_hash(entries),
            "items_count": len(entries),
            "complete": 0 if gaps else 1,
            "gaps": "; ".join(gaps),
            "created_by": actor,
            "created_at": ec.stamp(),
        },
        {"code": code, "report": report_code, "items": len(entries), "gaps": gaps},
    )
    for entry in entries:
        ec.insert_child(
            db,
            "esg_evidence_items",
            {
                key: entry[key]
                for key in ("kind", "reference_id", "reference_code", "sha256", "detail")
            }
            | {"pack_id": pack_id},
        )
    return get_pack(db, code)


def pack_completeness(db: Database, code: str) -> dict[str, Any]:
    pack = get_pack(db, code)
    items = pack_items(db, code)
    by_kind: dict[str, int] = {}
    for item in items:
        by_kind[str(item["kind"])] = by_kind.get(str(item["kind"]), 0) + 1
    return {
        "code": code,
        "report_code": pack["report_code"],
        "status": pack["status"],
        "complete": pack["is_complete"],
        "gaps": pack["gap_list"],
        "waiver_reason": pack["waiver_reason"],
        "items_count": int(pack["items_count"]),
        "items_by_kind": dict(sorted(by_kind.items())),
        "manifest_hash": pack["manifest_hash"],
    }


@mutation
def seal_pack(db: Database, actor: str, code: str, on: str, waiver_reason: str = "") -> Row:
    pack = get_pack(db, code)
    if pack["status"] != "open":
        raise StateError(f"evidence pack {code} is already sealed")
    waiver = v.optional_text(waiver_reason, "waiver reason", 1000)
    if pack["gap_list"] and not waiver:
        raise ConflictError(
            f"evidence pack {code} has gaps ({'; '.join(pack['gap_list'])}); "
            "sealing needs an explicit waiver reason"
        )
    sealed_on = v.parse_date(on, "sealed date").isoformat()
    db.execute(
        "UPDATE esg_evidence_packs SET status = 'sealed', sealed_by = ?, sealed_on = ?,"
        " waiver_reason = ? WHERE id = ?",
        (actor, sealed_on, waiver, pack["id"]),
    )
    ec.audit(
        db,
        actor,
        "esg_evidence_pack.seal",
        "esg_evidence_pack",
        int(pack["id"]),
        {"code": code, "waiver": waiver},
    )
    return get_pack(db, code)


def verify_pack(db: Database, code: str) -> dict[str, Any]:
    """Recompute every manifest hash from the records as they now stand."""
    pack = get_pack(db, code)
    report = get_report(db, str(pack["report_code"]))
    current = {(entry["kind"], entry["reference_id"]): entry for entry in _source_rows(db, report)}
    changed: list[str] = []
    missing: list[str] = []
    for item in pack_items(db, code):
        key = (str(item["kind"]), int(item["reference_id"]))
        entry = current.get(key)
        label = f"{key[0]}:{item['reference_code'] or key[1]}"
        if entry is None:
            missing.append(label)
        elif entry["sha256"] != item["sha256"]:
            changed.append(label)
    stored = [
        {"kind": str(i["kind"]), "reference_id": int(i["reference_id"]), "sha256": str(i["sha256"])}
        for i in pack_items(db, code)
    ]
    return {
        "code": code,
        "report_code": pack["report_code"],
        "status": pack["status"],
        "manifest_hash": pack["manifest_hash"],
        "manifest_intact": _manifest_hash(stored) == pack["manifest_hash"],
        "changed": changed,
        "missing": missing,
        "verified": not changed and not missing,
    }
