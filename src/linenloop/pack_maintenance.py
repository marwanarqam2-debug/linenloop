"""Pack maintenance: reprocessing, quarantine and expiry.

The second half of the pack lifecycle, after issue and return:
soiled, expired and quarantined packs go back through a finished
thermal wash batch or are retired, and the expiry sweep moves packs
past their date out of the sterile pool with an exact report.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.healthcare_common import date_of, require_count, set_pack_status
from linenloop.laundry import get_batch
from linenloop.sterile_packs import PACK_SELECT, get_pack, list_packs


@mutation
def reprocess_pack(db: Database, actor: str, code: str, wash_batch_code: str, at: str) -> Row:
    """Send a soiled/expired/quarantined pack back through the wash."""
    pack = get_pack(db, code)
    if pack["status"] not in ("returned_soiled", "expired", "quarantined", "opened"):
        raise StateError(f"pack {code} is {pack['status']}; it cannot be reprocessed")
    batch = get_batch(db, wash_batch_code)
    if batch["status"] != "done" or batch["program"] != "thermal_disinfect":
        raise ConflictError(
            f"wash batch {wash_batch_code} is {batch['status']} on"
            f" {batch['program']}; reprocessing needs a finished thermal batch"
        )
    set_pack_status(
        db,
        actor,
        pack,
        "reprocess",
        "assembled",
        at,
        extra={
            "wash_batch_id": int(batch["id"]),
            "sterilised_at": None,
            "expires_on": None,
            "holder_customer_id": None,
            "holder_site_id": None,
            "issued_at": None,
            "opened_at": None,
            "quarantine_reason": "",
            "assembled_on": date_of(at, "at").isoformat(),
        },
        reference=wash_batch_code,
    )
    db.audit(actor, "pack.reprocess", "sterile_pack", int(pack["id"]), {"code": code})
    return get_pack(db, code)


@mutation
def quarantine_pack(db: Database, actor: str, code: str, reason: str, at: str) -> Row:
    pack = get_pack(db, code)
    if pack["status"] not in ("assembled", "sterile", "issued", "reserved"):
        raise StateError(f"pack {code} is {pack['status']}; it cannot be quarantined")
    set_pack_status(
        db,
        actor,
        pack,
        "quarantine",
        "quarantined",
        at,
        extra={"quarantine_reason": v.require_text(reason, "reason", 500)},
        detail=reason,
    )
    db.audit(
        actor, "pack.quarantine", "sterile_pack", int(pack["id"]), {"code": code, "reason": reason}
    )
    return get_pack(db, code)


@mutation
def release_pack_quarantine(
    db: Database, actor: str, code: str, disposition: str, at: str, note: str = ""
) -> Row:
    """Release a quarantined pack to assembled, sterile, or retired."""
    disposition = v.require_choice(disposition, ("assembled", "sterile", "retired"), "disposition")
    pack = get_pack(db, code)
    if pack["status"] != "quarantined":
        raise StateError(f"pack {code} is {pack['status']}, not quarantined")
    if disposition == "sterile":
        if not pack["sterilised_at"] or not pack["expires_on"]:
            raise StateError(f"pack {code} was never sterilised; it cannot be sterile")
        if date_of(at, "at") > v.parse_date(str(pack["expires_on"]), "expires on"):
            raise StateError(f"pack {code} expired on {pack['expires_on']}")
    extra: dict[str, object] = {"quarantine_reason": ""}
    if disposition == "assembled":
        extra.update({"sterilised_at": None, "expires_on": None})
    if disposition == "retired":
        extra.update({"holder_customer_id": None, "holder_site_id": None})
    set_pack_status(
        db, actor, pack, "quarantine_release", disposition, at, extra=extra, detail=note
    )
    db.audit(
        actor,
        "pack.quarantine_release",
        "sterile_pack",
        int(pack["id"]),
        {"code": code, "to": disposition},
    )
    return get_pack(db, code)


@mutation
def expire_packs(db: Database, actor: str, as_of: str) -> dict[str, object]:
    """Sweep sterile/issued packs past expiry; report exactly which."""
    on = v.parse_date(as_of, "as-of date")
    rows = db.query(
        f"{PACK_SELECT} WHERE p.status IN ('sterile', 'issued')"
        " AND p.expires_on IS NOT NULL AND p.expires_on < ? ORDER BY p.code",
        (on.isoformat(),),
    )
    for pack in rows:
        set_pack_status(
            db,
            actor,
            pack,
            "expire",
            "expired",
            f"{on.isoformat()}T00:00",
            detail=f"expired {pack['expires_on']}",
        )
    if rows:
        db.audit(
            actor,
            "pack.expire",
            "sterile_pack",
            None,
            {"as_of": on.isoformat(), "packs": [str(r["code"]) for r in rows]},
        )
    return {
        "as_of": on.isoformat(),
        "expired": len(rows),
        "pack_codes": [str(row["code"]) for row in rows],
    }


def expiring_packs(db: Database, as_of: str, within_days: int) -> list[Row]:
    on = v.parse_date(as_of, "as-of date")
    require_count(within_days, "within days", 0, 3650)
    rows = list_packs(db, status="sterile", limit=10000)
    result = []
    for row in rows:
        if not row["expires_on"]:
            continue
        days_left = (v.parse_date(str(row["expires_on"]), "expires on") - on).days
        if days_left <= within_days:
            result.append({**row, "days_left": days_left})
    return result


def pack_availability(db: Database, as_of: str) -> list[Row]:
    """Sterile, unexpired packs and their value, by pack type."""
    on = v.parse_date(as_of, "as-of date")
    return db.query(
        "SELECT t.code AS pack_type_code, t.method,"
        " COUNT(p.id) AS sterile_packs,"
        " COALESCE(SUM(CASE WHEN p.id IS NOT NULL THEN t.price_cents END), 0)"
        "   AS value_cents,"
        " MIN(p.expires_on) AS earliest_expiry"
        " FROM sterile_pack_types t"
        " LEFT JOIN sterile_packs p ON p.pack_type_id = t.id"
        "   AND p.status = 'sterile' AND p.expires_on >= ?"
        " WHERE t.status = 'active'"
        " GROUP BY t.id ORDER BY t.code",
        (on.isoformat(),),
    )
