"""PPE compliance: does each wearer hold enough valid protection?

Compliance is computed, never stored: a requirement, the assets a
wearer actually holds, their expiry and inspection dates, and any
required fit test, all judged at a stated ``as_of`` date. An asset
counts only when it is issued to that wearer, unexpired, and not
overdue for inspection. Everything else is named as a problem --
missing, expired, inspection overdue, or fit test -- so an
escalation can say what is wrong, not merely that something is.

Requirement scope: customer always; site and department narrow when
stated; a contract-scoped requirement applies while the contract is
live at the wearer's site (or customer-wide when the contract names
no site) and the date falls inside the contract term.
"""

from __future__ import annotations

from linenloop import workwear_common as w
from linenloop.customers import get_customer
from linenloop.db import Database, Row
from linenloop.sites import get_site
from linenloop.uniforms import get_wearer

PROBLEM_KINDS = ("missing", "expired", "inspection_overdue", "fit_test")


def _requirements(db: Database, customer_id: int, as_of: str) -> list[Row]:
    return db.query(
        "SELECT r.*, cat.code AS category_code,"
        " cat.requires_fit_test AS requires_fit_test,"
        " ct.site_id AS contract_site_id, ct.status AS contract_status,"
        " ct.starts_on AS contract_starts_on, ct.ends_on AS contract_ends_on"
        " FROM ppe_requirements r"
        " JOIN ppe_categories cat ON cat.id = r.category_id"
        " LEFT JOIN contracts ct ON ct.id = r.contract_id"
        " WHERE r.customer_id = ? AND r.status = 'active'"
        " AND r.effective_from <= ?"
        " AND (r.effective_to IS NULL OR r.effective_to >= ?)"
        " ORDER BY r.code",
        (customer_id, as_of, as_of),
    )


def _applies(requirement: Row, wearer: Row, as_of: str) -> bool:
    if requirement["site_id"] is not None and requirement["site_id"] != wearer["site_id"]:
        return False
    if requirement["department"] and requirement["department"] != wearer["department"]:
        return False
    if requirement["contract_id"] is not None:
        if requirement["contract_status"] not in ("active", "paused"):
            return False
        if str(requirement["contract_starts_on"]) > as_of:
            return False
        ends = requirement["contract_ends_on"]
        if ends is not None and str(ends) < as_of:
            return False
        contract_site = requirement["contract_site_id"]
        if contract_site is not None and contract_site != wearer["site_id"]:
            return False
    return True


def _holdings(db: Database, customer_id: int) -> dict[tuple[int, int], list[Row]]:
    """Open holdings grouped by (wearer, category), one query total."""
    rows = db.query(
        "SELECT i.wearer_id, a.category_id, a.code AS asset_code,"
        " a.status AS asset_status, a.expires_on, a.next_inspection_on"
        " FROM ppe_issues i"
        " JOIN ppe_assets a ON a.id = i.asset_id"
        " JOIN wearers wr ON wr.id = i.wearer_id"
        " WHERE wr.customer_id = ? AND i.status = 'issued'"
        " ORDER BY a.code",
        (customer_id,),
    )
    grouped: dict[tuple[int, int], list[Row]] = {}
    for row in rows:
        key = (int(row["wearer_id"]), int(row["category_id"]))
        grouped.setdefault(key, []).append(row)
    return grouped


def _fit_ok(db: Database, customer_id: int, as_of: str) -> set[tuple[int, int]]:
    """(wearer, category) pairs whose latest fit test passes and is live."""
    rows = db.query(
        "SELECT f.wearer_id, f.category_id, f.result, f.expires_on"
        " FROM ppe_fit_tests f JOIN wearers wr ON wr.id = f.wearer_id"
        " WHERE wr.customer_id = ? AND f.tested_on <= ?"
        " ORDER BY f.tested_on, f.id",
        (customer_id, as_of),
    )
    latest: dict[tuple[int, int], Row] = {}
    for row in rows:  # ordered oldest first; later rows overwrite
        latest[(int(row["wearer_id"]), int(row["category_id"]))] = row
    return {
        key
        for key, row in latest.items()
        if row["result"] == "pass" and str(row["expires_on"]) >= as_of
    }


def _assess(
    requirement: Row,
    wearer: Row,
    holdings: dict[tuple[int, int], list[Row]],
    fit_ok: set[tuple[int, int]],
    as_of: str,
) -> Row:
    held = holdings.get((int(wearer["id"]), int(requirement["category_id"])), [])
    valid: list[str] = []
    invalid: list[Row] = []
    for asset in held:
        reasons: list[str] = []
        if asset["asset_status"] != "issued":
            reasons.append(str(asset["asset_status"]))
        if str(asset["expires_on"]) < as_of:
            reasons.append("expired")
        if str(asset["next_inspection_on"]) < as_of:
            reasons.append("inspection_overdue")
        if reasons:
            invalid.append({"asset_code": asset["asset_code"], "reasons": reasons})
        else:
            valid.append(str(asset["asset_code"]))
    required = int(requirement["min_quantity"])
    shortfall = max(0, required - len(valid))
    fit_required = bool(requirement["requires_fit_test"])
    fit_passed = (int(wearer["id"]), int(requirement["category_id"])) in fit_ok
    problems: list[str] = []
    if shortfall:
        flat = [reason for entry in invalid for reason in entry["reasons"]]
        if "expired" in flat:
            problems.append("expired")
        elif "inspection_overdue" in flat or "quarantined" in flat:
            problems.append("inspection_overdue")
        else:
            problems.append("missing")
    if fit_required and not fit_passed:
        problems.append("fit_test")
    return {
        "requirement_code": requirement["code"],
        "category_code": requirement["category_code"],
        "required": required,
        "valid_held": len(valid),
        "valid_assets": valid,
        "invalid_assets": invalid,
        "shortfall": shortfall,
        "fit_test_required": fit_required,
        "fit_test_ok": fit_passed if fit_required else None,
        "problems": problems,
        "compliant": not problems,
    }


def _wearer_row(
    wearer: Row,
    requirements: list[Row],
    holdings: dict[tuple[int, int], list[Row]],
    fit_ok: set[tuple[int, int]],
    as_of: str,
) -> Row:
    lines = [
        _assess(requirement, wearer, holdings, fit_ok, as_of)
        for requirement in requirements
        if _applies(requirement, wearer, as_of)
    ]
    return {
        "wearer_code": wearer["code"],
        "customer_code": wearer["customer_code"],
        "site_code": wearer["site_code"],
        "department": wearer["department"],
        "as_of": as_of,
        "requirements": lines,
        "compliant": all(line["compliant"] for line in lines),
        "problem_count": sum(len(line["problems"]) for line in lines),
    }


def wearer_compliance(db: Database, wearer_code: str, as_of: str) -> Row:
    """One wearer's compliance at a date, requirement by requirement.

    A wearer with no applicable requirements is compliant with an
    empty requirement list -- stated, so "no rule" and "rule met"
    are distinguishable in the answer.
    """
    day = w.parse_day(as_of, "as of").isoformat()
    wearer = get_wearer(db, wearer_code)
    customer_id = int(wearer["customer_id"])
    return _wearer_row(
        wearer,
        _requirements(db, customer_id, day),
        _holdings(db, customer_id),
        _fit_ok(db, customer_id, day),
        day,
    )


def site_compliance(
    db: Database, customer_code: str, as_of: str, site_code: str | None = None
) -> Row:
    """Compliance roll-up for a customer's active wearers, optionally one site.

    The rate is floored basis points (never rounded up). With no
    active wearers the rate is ``None``, not 100%: an empty site is
    not a compliant site, it is an unmeasured one.
    """
    day = w.parse_day(as_of, "as of").isoformat()
    customer = get_customer(db, customer_code)
    site_id: int | None = None
    if site_code is not None:
        site_id = int(get_site(db, customer_code, site_code)["id"])
    wearers = db.query(
        "SELECT wr.*, cu.code AS customer_code, s.code AS site_code"
        " FROM wearers wr JOIN customers cu ON cu.id = wr.customer_id"
        " LEFT JOIN customer_sites s ON s.id = wr.site_id"
        " WHERE wr.customer_id = ? AND wr.status = 'active'"
        " AND (? IS NULL OR wr.site_id = ?) ORDER BY wr.code",
        (customer["id"], site_id, site_id),
    )
    requirements = _requirements(db, int(customer["id"]), day)
    holdings = _holdings(db, int(customer["id"]))
    fit_ok = _fit_ok(db, int(customer["id"]), day)
    rows = [_wearer_row(wearer, requirements, holdings, fit_ok, day) for wearer in wearers]
    compliant = sum(1 for row in rows if row["compliant"])
    return {
        "customer_code": customer_code,
        "site_code": site_code,
        "as_of": day,
        "wearers": len(rows),
        "compliant_wearers": compliant,
        "non_compliant_wearers": len(rows) - compliant,
        "compliance_bps": w.bps_of(compliant, len(rows)) if rows else None,
        "rows": rows,
    }
