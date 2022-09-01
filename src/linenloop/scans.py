"""Bulk scan imports: a handheld file of tags, judged line by line.

A scanner dump is evidence, not truth. Each line is classified against
the register -- accepted, unknown tag, duplicate within the file,
wrong site or plant, illegal transition, stale clock -- and every
line is stored with its outcome so an operator can work the anomaly
list afterwards. Accepted lines move their pieces; anomalous lines
move nothing. The import header (event, place, time) is validated as
a whole first: a header that names a nonexistent site fails the file,
because then every line's judgement would be meaningless.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ValidationError
from linenloop.piece_lifecycle import (
    EVENT_KINDS,
    ScanContext,
    apply_event,
    classify_event,
    resolve_context,
)
from linenloop.pieces import find_piece, normalise_scan
from linenloop.records import ensure_new_code, fetch_by_code

SCAN_SOURCES = ("handheld", "rfid_gate", "tunnel", "manual", "file")
OUTCOMES = (
    "accepted",
    "unknown_tag",
    "duplicate",
    "wrong_site",
    "wrong_plant",
    "wrong_programme",
    "illegal_transition",
    "stale_clock",
    "malformed",
)

_SELECT = (
    "SELECT s.*, pl.code AS plant_code, cu.code AS customer_code,"
    " st.code AS site_code, b.code AS batch_code, d.code AS delivery_code"
    " FROM scan_imports s"
    " LEFT JOIN plants pl ON pl.id = s.plant_id"
    " LEFT JOIN customers cu ON cu.id = s.customer_id"
    " LEFT JOIN customer_sites st ON st.id = s.site_id"
    " LEFT JOIN wash_batches b ON b.id = s.batch_id"
    " LEFT JOIN deliveries d ON d.id = s.delivery_id"
)


def parse_scan_text(text: str) -> list[str]:
    """Tags from scanner text: one per line, or comma/space separated.

    Blank lines and ``#`` comments (scanner headers) are skipped; a
    token containing characters no tag may carry is kept so it can be
    reported as a malformed line rather than vanishing.
    """
    tags: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        for token in stripped.replace(",", " ").split():
            tags.append(token)
    return tags


@mutation
def import_scans(
    db: Database,
    actor: str,
    code: str,
    event_kind: str,
    tags: list[str],
    scanned_at: str | None = None,
    source: str = "handheld",
    plant_code: str | None = None,
    customer_code: str | None = None,
    site_code: str | None = None,
    batch_code: str | None = None,
    delivery_code: str | None = None,
) -> dict[str, object]:
    """Import one scanner file; returns the summary and anomaly lines."""
    code = v.require_code(code, "scan import code")
    ensure_new_code(db, "scan_imports", code, "scan import")
    event_kind = v.require_choice(event_kind, EVENT_KINDS, "event kind")
    source = v.require_choice(source, SCAN_SOURCES, "scan source")
    if not tags:
        raise ValidationError("scan import has no tags")
    if len(tags) > 50000:
        raise ValidationError(f"scan import has {len(tags)} tags; the limit is 50000")
    stamp = v.parse_moment(scanned_at, "scanned at").isoformat() if scanned_at else utc_now()
    context = resolve_context(db, plant_code, customer_code, site_code, batch_code, delivery_code)
    cursor = db.execute(
        "INSERT INTO scan_imports (code, source, event_kind, plant_id, customer_id,"
        " site_id, batch_id, delivery_id, scanned_at, total_lines, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            source,
            event_kind,
            context.plant_id,
            context.customer_id,
            context.site_id,
            context.batch_id,
            context.delivery_id,
            stamp,
            len(tags),
            actor,
            utc_now(),
        ),
    )
    import_id = int(cursor.lastrowid or 0)
    seen: set[str] = set()
    accepted = 0
    anomalies: list[Row] = []
    for line_number, raw in enumerate(tags, start=1):
        tag = normalise_scan(raw)
        outcome, detail, piece = _judge(db, tag, event_kind, context, stamp, seen)
        piece_id = int(piece["id"]) if piece else None
        seen.add(tag)
        if outcome == "accepted" and piece is not None:
            apply_event(db, actor, piece, event_kind, context, stamp, source=source)
            accepted += 1
        db.execute(
            "INSERT INTO scan_lines (import_id, line_number, tag, outcome, piece_id, detail)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (import_id, line_number, tag, outcome, piece_id, detail),
        )
        if outcome != "accepted":
            anomalies.append(
                {"line_number": line_number, "tag": tag, "outcome": outcome, "detail": detail}
            )
    db.execute(
        "UPDATE scan_imports SET accepted = ?, anomalies = ?, status = ? WHERE id = ?",
        (accepted, len(anomalies), "partial" if anomalies else "complete", import_id),
    )
    db.audit(
        actor,
        "scan.import",
        "scan_import",
        import_id,
        {"code": code, "accepted": accepted, "anomalies": len(anomalies)},
    )
    return {
        "code": code,
        "event_kind": event_kind,
        "total_lines": len(tags),
        "accepted": accepted,
        "anomalies": len(anomalies),
        "status": "partial" if anomalies else "complete",
        "anomaly_lines": anomalies,
    }


def _judge(
    db: Database,
    tag: str,
    event_kind: str,
    context: ScanContext,
    stamp: str,
    seen: set[str],
) -> tuple[str, str, Row | None]:
    if not tag or len(tag) > 64 or any(char.isspace() for char in tag):
        return ("malformed", "tag is blank, overlong or contains spaces", None)
    if tag in seen:
        piece = find_piece(db, tag)
        return (
            "duplicate",
            "tag already appeared in this file; the first scan stands",
            piece,
        )
    piece = find_piece(db, tag)
    if piece is None:
        return ("unknown_tag", "no piece carries this tag", None)
    if piece["last_scan_at"] and stamp < str(piece["last_scan_at"]):
        return (
            "stale_clock",
            f"scan at {stamp} predates last scan {piece['last_scan_at']}",
            piece,
        )
    outcome, detail = classify_event(db, piece, event_kind, context)
    return (outcome, detail, piece)


def get_scan_import(db: Database, code: str) -> Row:
    return fetch_by_code(db, _SELECT + " WHERE s.code = ?", code, "scan import", "scan import code")


def list_scan_imports(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    status = v.check_listing(limit, status, ("complete", "partial"))
    return db.query(
        _SELECT + " WHERE (? IS NULL OR s.status = ?) ORDER BY s.id DESC LIMIT ?",
        (status, status, limit),
    )


def scan_lines(db: Database, code: str, outcome: str | None = None) -> list[Row]:
    """Stored lines of one import, optionally only one outcome."""
    record = get_scan_import(db, code)
    if outcome is not None:
        outcome = v.require_choice(outcome, OUTCOMES, "outcome")
    return db.query(
        "SELECT line_number, tag, outcome, detail FROM scan_lines"
        " WHERE import_id = ? AND (? IS NULL OR outcome = ?)"
        " ORDER BY line_number",
        (record["id"], outcome, outcome),
    )


def anomaly_summary(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Anomalies by outcome and source over a period: scanner health."""
    start, end = v.parse_period(period_start, period_end)
    return db.query(
        "SELECT s.source, l.outcome, COUNT(*) AS lines"
        " FROM scan_lines l JOIN scan_imports s ON s.id = l.import_id"
        " WHERE substr(s.scanned_at, 1, 10) BETWEEN ? AND ? AND l.outcome != 'accepted'"
        " GROUP BY s.source, l.outcome ORDER BY lines DESC, s.source, l.outcome",
        (start.isoformat(), end.isoformat()),
    )


def reconcile_manifest(
    db: Database, expected_tags: list[str], scanned_tags: list[str]
) -> dict[str, object]:
    """Expected versus scanned: missing, extra and unknown, named.

    The cage count at a delivery: what the manifest said should be
    there against what the gate read. Duplicates in either list are
    reported, not deduplicated away.
    """
    expected = [normalise_scan(tag) for tag in expected_tags]
    scanned = [normalise_scan(tag) for tag in scanned_tags]
    expected_set, scanned_set = set(expected), set(scanned)
    unknown = sorted(tag for tag in scanned_set if find_piece(db, tag) is None)
    return {
        "expected": len(expected),
        "scanned": len(scanned),
        "matched": len(expected_set & scanned_set),
        "missing": sorted(expected_set - scanned_set),
        "extra": sorted(scanned_set - expected_set),
        "unknown_tags": unknown,
        "duplicate_scans": sorted({t for t in scanned if scanned.count(t) > 1}),
        "duplicate_expected": sorted({t for t in expected if expected.count(t) > 1}),
    }
