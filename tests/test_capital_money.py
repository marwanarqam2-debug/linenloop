"""Exact money reconciliation: no cent or basis point is invented.

These tests recompute the identities from raw table sums rather
than trusting the domain's returned rows, across odd-cent inputs
chosen so naive per-line rounding would drift.
"""

from __future__ import annotations

from capital_seed import (
    SECOND,
    breached_test,
    capital_world,
    finalised_pack,
    funded_batch,
    paid_claim,
)
from conftest import ACTOR
from linenloop import capital_claims, capital_covenants, capital_factoring, capital_packs
from linenloop.capital_settlement import settle_batch
from linenloop.db import Database


def _sum(db: Database, sql: str, params: tuple[object, ...] = ()) -> int:
    row = db.query_one(sql, params)
    return int(row["total"]) if row and row["total"] is not None else 0


def test_factor_apportionment_sums_exactly(db: Database) -> None:
    capital_world(db)
    funded_batch(db)
    batch = capital_factoring.get_batch(db, "FB-1")
    # Gross 600006: advance 80% = 480004.8 -> 480005, fee 1.5% = 9000.09 -> 9000.
    assert batch["gross_cents"] == 600_006
    assert batch["advance_cents"] == 480_005
    assert batch["fee_cents"] == 9_000
    assert batch["reserve_cents"] == 120_001
    for column, expected in (
        ("face_cents", 600_006),
        ("advance_cents", 480_005),
        ("fee_cents", 9_000),
        ("reserve_cents", 120_001),
    ):
        total = _sum(
            db,
            f"SELECT COALESCE(SUM({column}), 0) AS total FROM capital_factor_lines"  # noqa: S608
            " WHERE batch_id = ?",
            (batch["id"],),
        )
        assert total == expected, column
    for line in batch["lines"]:
        assert line["reserve_cents"] == line["face_cents"] - line["advance_cents"]


def test_settlement_identity_both_recourse_kinds(db: Database) -> None:
    capital_world(db)
    collections = (("INV-A", 100_001), ("INV-B", 200_002), ("INV-C", 100_000))
    # Recourse first; settling frees the invoices for the second batch.
    funded_batch(db, "FB-R", "recourse")
    for invoice, amount in collections:
        capital_factoring.record_collection(db, ACTOR, "FB-R", invoice, amount, "2027-03-15")
    settled = settle_batch(db, SECOND, "FB-R", "2027-04-02")
    assert (
        settled["collected_cents"]
        == settled["advance_cents"]
        + settled["fee_cents"]
        + settled["release_cents"]
        - settled["repayment_cents"]
    )
    assert settled["shortfall_cents"] == settled["gross_cents"] - settled["collected_cents"]
    line_shortfall = _sum(
        db,
        "SELECT COALESCE(SUM(shortfall_cents), 0) AS total FROM capital_factor_lines"
        " WHERE batch_id = ?",
        (settled["id"],),
    )
    assert line_shortfall == settled["shortfall_cents"]
    # Same economics, non-recourse: the factor absorbs the shortfall.
    funded_batch(db, "FB-N", "non_recourse")
    for invoice, amount in collections:
        capital_factoring.record_collection(db, ACTOR, "FB-N", invoice, amount, "2027-05-15")
    settled = settle_batch(db, SECOND, "FB-N", "2027-06-02")
    assert settled["repayment_cents"] == 0
    assert settled["factor_loss_cents"] == 89_002
    assert (
        settled["collected_cents"] + settled["factor_loss_cents"]
        == settled["advance_cents"] + settled["fee_cents"] + settled["release_cents"]
    )


def test_recovery_instalments_never_drift(db: Database) -> None:
    capital_world(db)
    paid_claim(db)
    # Odd instalments: the cumulative split must stay exact.
    for amount in (1, 33_333, 66_667, 99_999):
        claim = capital_claims.record_recovery(db, ACTOR, "CLM-1", amount, "2027-03-01")
        assert (
            claim["insurer_recovery_cents"] + claim["retained_recovery_cents"]
            == claim["recovered_cents"]
        )
        assert claim["insurer_recovery_cents"] <= claim["paid_cents"]
    assert claim["recovered_cents"] == 200_000
    # 90% of 200000 exactly, however it was instalment-split.
    assert claim["insurer_recovery_cents"] == 180_000
    assert claim["retained_recovery_cents"] == 20_000


def test_pack_reconciles_to_lines_and_source_tables(db: Database) -> None:
    capital_world(db)
    paid_claim(db)  # paid 351000 on 2027-02-10, inside Q1
    funded_batch(db)  # gross 600006 funded 2027-03-01, inside Q1
    capital_covenants.record_test(
        db, ACTOR, "TST-IC", "COV-IC", "2027-03-31", 2_000_000, 500_000, "2027-04-10"
    )
    finalised_pack(db)
    pack = capital_packs.get_pack(db, "PACK-Q1")
    assert pack["revenue_cents"] == 1_500_000
    assert pack["receivables_cents"] == 700_000
    buckets = (
        pack["ageing_current_cents"]
        + pack["ageing_1_30_cents"]
        + pack["ageing_31_60_cents"]
        + pack["ageing_61_90_cents"]
        + pack["ageing_90_plus_cents"]
    )
    assert buckets == pack["receivables_cents"]
    assert pack["ageing_current_cents"] == 300_000
    assert pack["ageing_90_plus_cents"] == 50_000
    shares = {row["customer_code"]: row["share_bps"] for row in pack["customers"]}
    assert shares == {"HTL-01": 5714, "HTL-02": 2857, "HTL-03": 1429}
    assert sum(shares.values()) == 10_000
    assert pack["top_customer_code"] == "HTL-01"
    assert pack["concentration_bps"] == 5714
    assert pack["customer_count"] == 3
    # Source-table snapshots for the period.
    assert pack["covenant_pass"] == 1
    assert pack["covenant_fail"] == 0
    assert pack["insured_limit_cents"] == 1_750_000
    assert pack["claims_paid_cents"] == 351_000
    assert pack["factored_gross_cents"] == 600_006
    # Raw line sums agree with the stored headlines.
    for kind, expected in (("revenue", 1_500_000), ("receivable", 700_000)):
        total = _sum(
            db,
            "SELECT COALESCE(SUM(amount_cents), 0) AS total FROM capital_pack_lines"
            " WHERE pack_id = ? AND line_kind = ?",
            (pack["id"], kind),
        )
        assert total == expected


def test_pack_covenant_counts_include_waived(db: Database) -> None:
    capital_world(db)
    breached_test(db)  # TST-1 pass 2027-03-31, TST-2 fail 2027-06-30
    capital_covenants.request_waiver(
        db, ACTOR, "WAV-1", "TST-2", "seasonal", "2027-07-15", "2027-12-31"
    )
    capital_covenants.decide_waiver(db, SECOND, "WAV-1", "approved", "2027-07-20")
    capital_packs.create_pack(
        db, ACTOR, "PACK-H1", "H1 pack", "2027-01-01", "2027-06-30", "2027-06-30"
    )
    capital_packs.add_pack_line(db, ACTOR, "PACK-H1", "revenue", "HTL-01", "REV-1", 100_000)
    pack = capital_packs.finalise_pack(db, ACTOR, "PACK-H1", "2027-07-25")
    assert pack["covenant_pass"] == 1
    assert pack["covenant_fail"] == 0
    assert pack["covenant_waived"] == 1
    # No receivable lines: ageing and concentration read as zero.
    assert pack["receivables_cents"] == 0
    assert pack["concentration_bps"] == 0
    assert pack["customers"] == []
