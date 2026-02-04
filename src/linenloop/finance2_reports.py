"""Finance-II reports: staleness, concentration, summaries, waterfall.

Each report answers one operator question with exact figures and
names its own gaps: a currency with no rate is reported as having
no rate (not as fresh), a settlement summary counts exceptions
beside the money, and the revenue waterfall shows when deferred
revenue will actually land rather than only how much is deferred.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.finance2_common import month_bounds
from linenloop.treasury import cash_position, get_bank_account
from linenloop.validation import add_months


def stale_fx_rates(db: Database, as_of: str, max_age_days: int) -> dict[str, Any]:
    """Active currencies whose rate in force is old, or missing.

    A prepared amount is only as good as its rate; this is the list
    to refresh before the next invoice run, oldest first.
    """
    day = v.parse_date(as_of, "as-of date")
    v.require_int(max_age_days, "max age days", 0, 3650)
    rows = db.query(
        "SELECT c.code, c.minor_exponent,"
        " (SELECT MAX(effective_on) FROM fx_rates fr"
        "   WHERE fr.currency_code = c.code AND fr.effective_on <= ?) AS latest_on,"
        " (SELECT rate_text FROM fx_rates fr WHERE fr.currency_code = c.code"
        "   AND fr.effective_on <= ? ORDER BY fr.effective_on DESC LIMIT 1) AS rate"
        " FROM currencies c WHERE c.status = 'active' AND c.code <> 'USD' ORDER BY c.code",
        (day.isoformat(), day.isoformat()),
    )
    lines: list[dict[str, Any]] = []
    for row in rows:
        latest = row["latest_on"]
        age = (day - v.parse_date(str(latest), "rate date")).days if latest else None
        lines.append(
            {
                "currency_code": row["code"],
                "minor_exponent": int(row["minor_exponent"]),
                "rate": row["rate"],
                "rate_effective_on": latest,
                "age_days": age,
                "stale": age is None or age > max_age_days,
            }
        )
    lines.sort(key=lambda line: (line["age_days"] is not None, -(line["age_days"] or 0)))
    return {
        "as_of": day.isoformat(),
        "max_age_days": max_age_days,
        "currencies": lines,
        "stale_currencies": [line["currency_code"] for line in lines if line["stale"]],
    }


def account_concentration(db: Database, as_of: str) -> dict[str, Any]:
    """Where USD cash sits, as exact basis-point shares per account.

    Concentration is a risk figure: one account holding nearly all
    the cash is one frozen account away from a liquidity problem the
    total alone would never show.
    """
    position = cash_position(db, as_of)
    usd = [
        row
        for row in position["accounts"]
        if row["currency_code"] == "USD" and row["status"] != "closed"
    ]
    total = sum(int(row["balance_cents"]) for row in usd)
    lines = [
        {
            "account_code": row["code"],
            "balance_cents": int(row["balance_cents"]),
            "share_bps": (int(row["balance_cents"]) * 10000 // total) if total > 0 else None,
            "below_minimum": bool(row["below_minimum"]),
        }
        for row in sorted(usd, key=lambda r: -int(r["balance_cents"]))
    ]
    return {
        "as_of": as_of,
        "total_usd_cents": total,
        "accounts": lines,
        "largest_share_bps": lines[0]["share_bps"] if lines else None,
    }


def movement_summary(
    db: Database, account_code: str, period_start: str, period_end: str
) -> dict[str, Any]:
    """Cash movements by kind over a period, reconciling to the balance.

    Opening balance at the period start plus the signed movement
    total must equal the closing balance; the report states whether
    it does instead of leaving the reader to trust the grouping.
    """
    start, end = v.parse_period(period_start, period_end)
    account = get_bank_account(db, account_code, end.isoformat())
    before = get_bank_account(db, account_code, (start - timedelta(days=1)).isoformat())
    rows = db.query(
        "SELECT kind, COUNT(*) AS n, COALESCE(SUM(amount_cents), 0) AS total"
        " FROM bank_movements WHERE account_id = ? AND value_on BETWEEN ? AND ?"
        " GROUP BY kind ORDER BY kind",
        (account["id"], start.isoformat(), end.isoformat()),
    )
    by_kind = {
        str(row["kind"]): {"count": int(row["n"]), "amount_cents": int(row["total"])}
        for row in rows
    }
    movement_total = sum(entry["amount_cents"] for entry in by_kind.values())
    # An account opened inside the period brings its opening balance
    # with it; counting it in the opening figure is what makes the
    # reconciliation identity hold for new accounts too.
    opened = v.parse_date(str(account["opened_on"]), "opened date")
    opening = int(before["balance_cents"]) + (
        int(account["opening_cents"]) if start <= opened <= end else 0
    )
    return {
        "account_code": account_code,
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "opening_cents": opening,
        "by_kind": by_kind,
        "movement_total_cents": movement_total,
        "closing_cents": int(account["balance_cents"]),
        "reconciles": opening + movement_total == int(account["balance_cents"]),
    }


def settlement_summary(db: Database, period_start: str, period_end: str) -> dict[str, Any]:
    """Settled money by gateway over a period, exceptions included.

    Grouped by settlement date on the lines, because that is when
    the gateway says the money moved; import date would group by
    whenever somebody got around to importing the file.
    """
    start, end = v.parse_period(period_start, period_end)
    rows = db.query(
        "SELECT pg.code AS gateway_code, sl.status, COUNT(*) AS n,"
        " COALESCE(SUM(sl.gross_cents), 0) AS gross,"
        " COALESCE(SUM(sl.fee_cents), 0) AS fee,"
        " COALESCE(SUM(sl.net_cents), 0) AS net"
        " FROM settlement_lines sl"
        " JOIN settlement_batches sb ON sb.id = sl.batch_id"
        " JOIN payment_gateways pg ON pg.id = sb.gateway_id"
        " WHERE sl.settled_on BETWEEN ? AND ?"
        " GROUP BY pg.code, sl.status ORDER BY pg.code, sl.status",
        (start.isoformat(), end.isoformat()),
    )
    gateways: dict[str, dict[str, Any]] = {}
    for row in rows:
        entry = gateways.setdefault(
            str(row["gateway_code"]),
            {
                "gateway_code": row["gateway_code"],
                "matched_lines": 0,
                "unmatched_lines": 0,
                "matched_gross_cents": 0,
                "matched_fee_cents": 0,
                "matched_net_cents": 0,
                "unmatched_gross_cents": 0,
            },
        )
        if row["status"] == "matched":
            entry["matched_lines"] = int(row["n"])
            entry["matched_gross_cents"] = int(row["gross"])
            entry["matched_fee_cents"] = int(row["fee"])
            entry["matched_net_cents"] = int(row["net"])
        else:
            entry["unmatched_lines"] = int(row["n"])
            entry["unmatched_gross_cents"] = int(row["gross"])
    exceptions = db.query_one(
        "SELECT COUNT(*) AS n FROM settlement_exceptions WHERE status = 'open'"
    )
    lines = [gateways[code] for code in sorted(gateways)]
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "gateways": lines,
        "matched_net_cents": sum(entry["matched_net_cents"] for entry in lines),
        "unmatched_gross_cents": sum(entry["unmatched_gross_cents"] for entry in lines),
        "open_exceptions": int(exceptions["n"]) if exceptions else 0,
    }


def revenue_waterfall(db: Database, as_of: str, months: int) -> dict[str, Any]:
    """When pending deferred revenue lands, month by month.

    Overdue pending lines (period ended, not yet recognised) land in
    the first month and are named as overdue: a waterfall that
    quietly spread them forward would hide a missed recognition.
    """
    day = v.parse_date(as_of, "as-of date")
    v.require_int(months, "months", 1, 60)
    first, _last = month_bounds(day)
    buckets: dict[str, int] = {}
    for index in range(months):
        buckets[add_months(first, index).isoformat()[:7]] = 0
    rows: list[Row] = db.query(
        "SELECT rl.period_start, rl.period_end, rl.amount_cents"
        " FROM revenue_schedule_lines rl"
        " JOIN revenue_schedules rs ON rs.id = rl.schedule_id"
        " WHERE rl.status = 'pending' AND rs.status = 'active'"
        " ORDER BY rl.period_start"
    )
    overdue_cents = 0
    beyond_cents = 0
    for row in rows:
        month = str(row["period_start"])[:7]
        amount = int(row["amount_cents"])
        if str(row["period_end"]) < day.isoformat():
            overdue_cents += amount
            month = first.isoformat()[:7]
        if month in buckets:
            buckets[month] += amount
        elif month > max(buckets):
            beyond_cents += amount
        else:  # pragma: no cover - past months are overdue by definition
            buckets[first.isoformat()[:7]] += amount
    lines: list[dict[str, Any]] = []
    cumulative = 0
    for month in sorted(buckets):
        cumulative += buckets[month]
        lines.append(
            {
                "month": month,
                "amount_cents": buckets[month],
                "cumulative_cents": cumulative,
            }
        )
    return {
        "as_of": day.isoformat(),
        "months": lines,
        "overdue_pending_cents": overdue_cents,
        "beyond_horizon_cents": beyond_cents,
        "total_pending_cents": cumulative + beyond_cents,
    }


def dunning_summary(db: Database, as_of: str) -> dict[str, Any]:
    """Open dunning exposure by action, with fees carried so far."""
    day = v.parse_date(as_of, "as-of date")
    rows = db.query(
        "SELECT action, status, COUNT(*) AS n,"
        " COALESCE(SUM(balance_cents), 0) AS balance,"
        " COALESCE(SUM(fee_cents), 0) AS fees"
        " FROM dunning_run_items GROUP BY action, status ORDER BY action, status"
    )
    by_action: dict[str, dict[str, int]] = {}
    for row in rows:
        entry = by_action.setdefault(
            str(row["action"]),
            {"items": 0, "open_items": 0, "balance_cents": 0, "fees_cents": 0},
        )
        entry["items"] += int(row["n"])
        entry["fees_cents"] += int(row["fees"])
        if row["status"] in ("pending", "sent"):
            entry["open_items"] += int(row["n"])
            entry["balance_cents"] += int(row["balance"])
    return {
        "as_of": day.isoformat(),
        "by_action": by_action,
        "open_balance_cents": sum(e["balance_cents"] for e in by_action.values()),
        "fees_cents": sum(e["fees_cents"] for e in by_action.values()),
    }


def dormant_accounts(db: Database, as_of: str, idle_days: int) -> dict[str, Any]:
    """Active accounts with no movement for ``idle_days`` or more.

    Cash sitting in an account nobody touches is either a reserve
    somebody forgot to name or an account that should close; either
    way it should be a decision, and this is the list to decide from.
    """
    day = v.parse_date(as_of, "as-of date")
    v.require_int(idle_days, "idle days", 1, 3650)
    position = cash_position(db, as_of)
    lines: list[dict[str, Any]] = []
    for row in position["accounts"]:
        if row["status"] != "active":
            continue
        last = db.query_one(
            "SELECT MAX(value_on) AS latest FROM bank_movements WHERE account_id = ?",
            (row["id"],),
        )
        latest = last["latest"] if last else None
        reference = latest or row["opened_on"]
        idle = (day - v.parse_date(str(reference), "reference date")).days
        if idle >= idle_days:
            lines.append(
                {
                    "account_code": row["code"],
                    "currency_code": row["currency_code"],
                    "balance_cents": int(row["balance_cents"]),
                    "last_movement_on": latest,
                    "idle_days": idle,
                }
            )
    return {
        "as_of": day.isoformat(),
        "idle_days": idle_days,
        "accounts": sorted(lines, key=lambda line: -int(line["idle_days"])),
    }
