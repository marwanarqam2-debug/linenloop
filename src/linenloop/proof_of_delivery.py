"""Proof of delivery: who received what, and the evidence for it.

The signature itself is never stored, only its SHA-256 hash: the
payload (typed name, drawn strokes, PIN entry) lives in the capture
device, and the hash is enough to verify a payload presented later
without holding a reusable signature image in the operations database.
A clean proof closes the delivery's evidence; an exception proof
(short, damaged, refused, left safe) does not, and a re-attempt may
add another record until one clean proof exists. Photo evidence is
metadata -- a reference plus the hash and capture time -- validated
for shape and for not postdating the receipt it evidences.
"""

from __future__ import annotations

import hashlib
import hmac
import re
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.deliveries import get_delivery
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import ensure_new_code, fetch_by_code, list_coded

SIGNATURE_METHODS = ("typed", "drawn", "pin")
EXCEPTION_KINDS = ("none", "short", "damaged", "refused", "left_safe")
_HASH_RE = re.compile(r"^[0-9a-f]{64}$")
# Exceptions where nobody signed: a refused or left-safe drop has no
# receiver to capture a signature from, and demanding one would make
# drivers invent it.
_UNSIGNED_EXCEPTIONS = ("refused", "left_safe")


def signature_hash(payload: str) -> str:
    """SHA-256 of a signature payload, the only form ever stored."""
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@mutation
def record_pod(
    db: Database,
    actor: str,
    code: str,
    delivery_code: str,
    received_by: str,
    received_at: str,
    signature_payload: str = "",
    signature_method: str = "typed",
    photo_ref: str = "",
    photo_hash: str = "",
    photo_taken_at: str | None = None,
    latitude: float | None = None,
    longitude: float | None = None,
    condition_notes: str = "",
    exception_kind: str = "none",
) -> Row:
    code = v.require_code(code, "proof of delivery code")
    method = v.require_choice(signature_method, SIGNATURE_METHODS, "signature method")
    exception = v.require_choice(exception_kind, EXCEPTION_KINDS, "exception kind")
    received = v.parse_moment(received_at, "received at")
    if received.tzinfo is not None:
        raise ValidationError("received at must be a local time without an offset")
    receiver = v.optional_text(received_by, "received by", 200)
    if exception not in _UNSIGNED_EXCEPTIONS and not receiver:
        raise ValidationError("received by must name who took the delivery")
    if exception in _UNSIGNED_EXCEPTIONS:
        digest = signature_hash(signature_payload) if signature_payload else ""
    else:
        if not signature_payload.strip():
            raise ValidationError("a signature payload is required for a signed proof")
        digest = signature_hash(signature_payload)
    photo_ref = v.optional_text(photo_ref, "photo reference", 500)
    photo_hash = photo_hash.strip().lower()
    taken = None
    if photo_ref:
        if not _HASH_RE.match(photo_hash):
            raise ValidationError("photo hash must be 64 lowercase hex characters")
        if not photo_taken_at:
            raise ValidationError("a photo needs its capture time")
        taken = v.parse_moment(photo_taken_at, "photo taken at")
        if taken > received:
            raise ValidationError("photo taken at must not be after the receipt it evidences")
    elif photo_hash or photo_taken_at:
        raise ValidationError("photo hash and capture time need a photo reference")
    if (latitude is None) != (longitude is None):
        raise ValidationError("coordinates need both latitude and longitude, or neither")
    lat = v.require_coordinate(latitude, "latitude", -90.0, 90.0) if latitude is not None else None
    lon = (
        v.require_coordinate(longitude, "longitude", -180.0, 180.0)
        if longitude is not None
        else None
    )
    ensure_new_code(db, "pod_records", code, "proof of delivery")
    delivery = get_delivery(db, delivery_code)
    if delivery["status"] not in ("dispatched", "delivered"):
        raise StateError(
            f"delivery {delivery_code} is {delivery['status']};"
            " proof is recorded once it is on the road"
        )
    clean = db.query_one(
        "SELECT code FROM pod_records WHERE delivery_id = ? AND exception_kind = 'none'",
        (delivery["id"],),
    )
    if clean is not None:
        raise ConflictError(
            f"delivery {delivery_code} already has clean proof {clean['code']};"
            " a second proof would contradict the first"
        )
    cursor = db.execute(
        "INSERT INTO pod_records (code, delivery_id, received_by, received_at,"
        " signature_hash, signature_method, photo_ref, photo_hash, photo_taken_at,"
        " latitude, longitude, condition_notes, exception_kind, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            delivery["id"],
            receiver,
            received.isoformat(timespec="minutes"),
            digest,
            method,
            photo_ref,
            photo_hash,
            taken.isoformat(timespec="minutes") if taken else None,
            lat,
            lon,
            v.optional_text(condition_notes, "condition notes"),
            exception,
            actor,
            utc_now(),
        ),
    )
    pod_id = int(cursor.lastrowid or 0)
    db.audit(
        actor,
        "pod.record",
        "pod_record",
        pod_id,
        {"code": code, "delivery": delivery_code, "exception": exception},
    )
    return get_pod(db, code)


def get_pod(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        "SELECT p.*, d.code AS delivery_code, d.status AS delivery_status"
        " FROM pod_records p JOIN deliveries d ON d.id = p.delivery_id WHERE p.code = ?",
        code,
        "proof of delivery",
        "proof of delivery code",
    )


def list_pods(
    db: Database,
    delivery_code: str | None = None,
    exception_kind: str | None = None,
    limit: int = 500,
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    if exception_kind is not None:
        exception_kind = v.require_choice(exception_kind, EXCEPTION_KINDS, "exception kind")
    rows = list_coded(db, "pod_records", limit, ("exception_kind", exception_kind))
    result = [get_pod(db, str(row["code"])) for row in rows]
    if delivery_code is not None:
        get_delivery(db, delivery_code)
        result = [row for row in result if row["delivery_code"] == delivery_code]
    result.sort(key=lambda row: (str(row["received_at"]), str(row["code"])))
    return result[:limit]


def pods_for_delivery(db: Database, delivery_code: str) -> list[Row]:
    return list_pods(db, delivery_code=delivery_code)


def verify_signature(db: Database, code: str, signature_payload: str) -> dict[str, Any]:
    """Check a presented payload against the stored hash.

    Constant-time comparison: the hash is evidence, and a timing side
    channel on evidence verification is a needless gift.
    """
    pod = get_pod(db, code)
    stored = str(pod["signature_hash"])
    verified = bool(stored) and hmac.compare_digest(stored, signature_hash(signature_payload))
    return {
        "code": code,
        "delivery_code": pod["delivery_code"],
        "signature_method": pod["signature_method"],
        "verified": verified,
    }


def coverage_report(db: Database, period_start: str, period_end: str) -> dict[str, Any]:
    """Delivered deliveries in a period, with and without clean proof.

    An exception proof is not coverage: a short or refused drop still
    owes the customer a resolution, so it stays on the missing list
    with its exception named.
    """
    start, end = v.parse_period(period_start, period_end)
    rows = db.query(
        "SELECT d.code AS delivery_code, d.scheduled_on, cu.code AS customer_code,"
        " (SELECT COUNT(*) FROM pod_records p WHERE p.delivery_id = d.id"
        "   AND p.exception_kind = 'none') AS clean_pods,"
        " (SELECT GROUP_CONCAT(p.exception_kind) FROM pod_records p"
        "   WHERE p.delivery_id = d.id AND p.exception_kind <> 'none')"
        "   AS exceptions"
        " FROM deliveries d JOIN contracts c ON c.id = d.contract_id"
        " JOIN customers cu ON cu.id = c.customer_id"
        " WHERE d.status = 'delivered' AND d.scheduled_on BETWEEN ? AND ?"
        " ORDER BY d.scheduled_on, d.code",
        (start.isoformat(), end.isoformat()),
    )
    missing = [
        {
            "delivery_code": row["delivery_code"],
            "scheduled_on": row["scheduled_on"],
            "customer_code": row["customer_code"],
            "exceptions": row["exceptions"] or "",
        }
        for row in rows
        if int(row["clean_pods"]) == 0
    ]
    covered = len(rows) - len(missing)
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "delivered": len(rows),
        "with_clean_pod": covered,
        "without_clean_pod": len(missing),
        "coverage_bps": covered * 10000 // len(rows) if rows else 10000,
        "missing": missing,
    }


def exception_summary(db: Database, period_start: str, period_end: str) -> dict[str, Any]:
    """Proof exceptions by kind, for receipts in a period."""
    start, end = v.parse_period(period_start, period_end)
    rows = db.query(
        "SELECT exception_kind, COUNT(*) AS records,"
        " COUNT(DISTINCT delivery_id) AS deliveries FROM pod_records"
        " WHERE substr(received_at, 1, 10) BETWEEN ? AND ?"
        " GROUP BY exception_kind ORDER BY exception_kind",
        (start.isoformat(), end.isoformat()),
    )
    by_kind = {kind: {"records": 0, "deliveries": 0} for kind in EXCEPTION_KINDS}
    for row in rows:
        by_kind[str(row["exception_kind"])] = {
            "records": int(row["records"]),
            "deliveries": int(row["deliveries"]),
        }
    total = sum(entry["records"] for entry in by_kind.values())
    exceptions = total - by_kind["none"]["records"]
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "by_kind": by_kind,
        "records": total,
        "exception_records": exceptions,
        "exception_bps": exceptions * 10000 // total if total else 0,
    }
