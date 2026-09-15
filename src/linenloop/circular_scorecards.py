"""Partner performance scorecards over an explicit period.

A scorecard judges one partner on what the records prove, not on
what the brochure claims: fibre-to-fibre yield on verified output
batches produced in the period, on-time receipt against the due
dates promised, and receipt accuracy -- grams landed against
grams shipped, so a partner who quietly loses five percent of
every load scores like it. The three components weight 4000,
3000 and 3000 basis points and combine exactly, rounded once,
with a letter grade beside the number.

A component with no evidence in the period scores zero and says
so through its denominator: a reuse partner with no output
batches has no yield, and inventing one would flatter exactly
the partners nobody has measured. Capacity utilisation for the
partner's current window rides along, because a brilliant partner
with no room left is a planning problem, not a recommendation.
The threshold is an explicit input and the negative answer --
below threshold -- is named on the card.
"""

from __future__ import annotations

from linenloop.arithmetic import grade_for_bps, ratio_bps, round_div
from linenloop.circular_common import require_bps, require_period, weighted_score_bps
from linenloop.circular_partners import committed_grams, get_partner
from linenloop.db import Database, Row

YIELD_WEIGHT_BPS = 4000
ON_TIME_WEIGHT_BPS = 3000
ACCURACY_WEIGHT_BPS = 3000


def partner_scorecard(
    db: Database,
    partner_code: str,
    period_start_on: str,
    period_end_on: str,
    threshold_bps: int = 7000,
) -> Row:
    """One partner's weighted score for a period, denominators shown."""
    partner = get_partner(db, partner_code)
    start, end = require_period(period_start_on, period_end_on)
    threshold = require_bps(threshold_bps, "threshold bps")
    bounds = (partner["id"], start.isoformat(), end.isoformat())
    shipments = db.query_one(
        "SELECT COUNT(*) AS n,"
        " COALESCE(SUM(grams), 0) AS shipped_grams,"
        " COALESCE(SUM(received_grams), 0) AS received_grams,"
        " COALESCE(SUM(discrepancy_grams), 0) AS discrepancy_grams,"
        " COALESCE(SUM(transport_cost_cents), 0) AS transport_cost_cents,"
        " COALESCE(SUM(CASE WHEN received_on <= due_on THEN 1 ELSE 0 END), 0)"
        "   AS on_time"
        " FROM circular_shipments"
        " WHERE partner_id = ? AND status = 'received'"
        " AND received_on BETWEEN ? AND ?",
        bounds,
    )
    rejected = db.query_one(
        "SELECT COUNT(*) AS n FROM circular_shipments"
        " WHERE partner_id = ? AND status = 'rejected'"
        " AND planned_on BETWEEN ? AND ?",
        bounds,
    )
    output = db.query_one(
        "SELECT COUNT(*) AS batches,"
        " COALESCE(SUM(b.input_grams), 0) AS input_grams,"
        " COALESCE(SUM(b.net_grams), 0) AS net_grams,"
        " COALESCE(SUM(b.contamination_grams), 0) AS contamination_grams"
        " FROM circular_output_batches b"
        " JOIN circular_shipments s ON s.id = b.shipment_id"
        " WHERE s.partner_id = ? AND b.status = 'verified'"
        " AND b.produced_on BETWEEN ? AND ?",
        bounds,
    )
    received_count = int(shipments["n"]) if shipments else 0
    shipped_grams = int(shipments["shipped_grams"]) if shipments else 0
    received_grams = int(shipments["received_grams"]) if shipments else 0
    on_time_count = int(shipments["on_time"]) if shipments else 0
    input_grams = int(output["input_grams"]) if output else 0
    net_grams = int(output["net_grams"]) if output else 0
    yield_bps = ratio_bps(net_grams, input_grams)
    on_time_bps = ratio_bps(on_time_count, received_count)
    accuracy_bps = ratio_bps(received_grams, shipped_grams)
    score = weighted_score_bps(
        [
            (YIELD_WEIGHT_BPS, yield_bps),
            (ON_TIME_WEIGHT_BPS, on_time_bps),
            (ACCURACY_WEIGHT_BPS, accuracy_bps),
        ]
    )
    committed = committed_grams(db, partner)
    transport = int(shipments["transport_cost_cents"]) if shipments else 0
    return {
        "partner_code": partner_code,
        "process_kind": partner["process_kind"],
        "status": partner["status"],
        "period_start_on": start.isoformat(),
        "period_end_on": end.isoformat(),
        "received_shipments": received_count,
        "rejected_shipments": int(rejected["n"]) if rejected else 0,
        "shipped_grams": shipped_grams,
        "received_grams": received_grams,
        "discrepancy_grams": int(shipments["discrepancy_grams"]) if shipments else 0,
        "discrepancy_bps": ratio_bps(
            int(shipments["discrepancy_grams"]) if shipments else 0, shipped_grams
        ),
        "on_time_shipments": on_time_count,
        "on_time_bps": on_time_bps,
        "verified_batches": int(output["batches"]) if output else 0,
        "input_grams": input_grams,
        "net_output_grams": net_grams,
        "contamination_grams": int(output["contamination_grams"]) if output else 0,
        "yield_bps": yield_bps,
        "accuracy_bps": accuracy_bps,
        "transport_cost_cents": transport,
        "transport_cents_per_kg": (
            round_div(transport * 1000, shipped_grams) if shipped_grams else 0
        ),
        "capacity_grams": partner["capacity_grams"],
        "committed_grams": committed,
        "utilisation_bps": ratio_bps(committed, int(partner["capacity_grams"])),
        "score_bps": score,
        "grade": grade_for_bps(score),
        "threshold_bps": threshold,
        "below_threshold": score < threshold,
    }


def scorecard_table(
    db: Database, period_start_on: str, period_end_on: str, threshold_bps: int = 7000
) -> list[Row]:
    """Every partner's scorecard for a period, best score first.

    Ranking is by exact score then partner code, so ties read the
    same way every time the report runs.
    """
    codes = [
        str(row["code"]) for row in db.query("SELECT code FROM circular_partners ORDER BY code")
    ]
    cards = [
        partner_scorecard(db, code, period_start_on, period_end_on, threshold_bps) for code in codes
    ]
    return sorted(cards, key=lambda card: (-int(card["score_bps"]), str(card["partner_code"])))
