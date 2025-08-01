"""Portfolio analysis and renewal candidates."""

from __future__ import annotations

from linenloop.arithmetic import ratio_bps
from linenloop.db import Database, Row
from linenloop.errors import StateError
from linenloop.market_portfolio import snapshot_lines, snapshot_row


def _finalised(db: Database, code: str) -> tuple[Row, list[Row]]:
    snapshot = snapshot_row(db, code)
    if snapshot["status"] != "finalised":
        raise StateError(f"portfolio snapshot {code} is {snapshot['status']}; finalise it first")
    return snapshot, snapshot_lines(db, int(snapshot["id"]))


def analyse_portfolio(db: Database, code: str) -> Row:
    """Margin bands, customer concentration and recommendation counts."""
    snapshot, lines = _finalised(db, code)
    target = int(snapshot["target_margin_bps"])
    bands = {"negative": 0, "below_target": 0, "at_or_above_target": 0}
    recommendations: dict[str, int] = {}
    by_customer: dict[str, int] = {}
    for line in lines:
        margin = int(line["margin_bps"])
        if margin < 0:
            key = "negative"
        elif margin < target:
            key = "below_target"
        else:
            key = "at_or_above_target"
        bands[key] += 1
        recommendations[str(line["recommendation"])] = (
            recommendations.get(str(line["recommendation"]), 0) + 1
        )
        by_customer[str(line["customer_code"])] = by_customer.get(
            str(line["customer_code"]), 0
        ) + int(line["revenue_cents"])
    top_customer, top_revenue = max(by_customer.items(), key=lambda item: (item[1], item[0]))
    top_share = ratio_bps(top_revenue, int(snapshot["revenue_cents"]))
    return {
        "code": code,
        "as_of": snapshot["as_of"],
        "contracts": len(lines),
        "revenue_cents": int(snapshot["revenue_cents"]),
        "cost_cents": int(snapshot["cost_cents"]),
        "margin_cents": int(snapshot["margin_cents"]),
        "margin_bps": int(snapshot["margin_bps"]),
        "target_margin_bps": target,
        "committed_pieces": int(snapshot["committed_pieces"]),
        "capacity_pieces": int(snapshot["capacity_pieces"]),
        "utilisation_bps": int(snapshot["utilisation_bps"]),
        "top_customer_code": top_customer,
        "top_customer_share_bps": top_share,
        "concentrated": top_share > 5000,
        "bands": [{"band": band, "contracts": count} for band, count in bands.items()],
        "recommendations": [
            {"recommendation": name, "contracts": count}
            for name, count in sorted(recommendations.items())
        ],
    }


def renewal_candidates(db: Database, code: str) -> list[Row]:
    """Lines needing a decision: renegotiate, exit, or renew soon."""
    _snapshot, lines = _finalised(db, code)
    return [
        {
            "contract_code": line["contract_code"],
            "customer_code": line["customer_code"],
            "margin_bps": int(line["margin_bps"]),
            "margin_cents": int(line["margin_cents"]),
            "committed_pieces": int(line["committed_pieces"]),
            "capacity_share_bps": int(line["capacity_share_bps"]),
            "contract_ends_on": line["contract_ends_on"],
            "recommendation": line["recommendation"],
            "reason": line["reason"],
        }
        for line in lines
        if line["recommendation"] in ("renegotiate", "exit", "renew")
    ]
