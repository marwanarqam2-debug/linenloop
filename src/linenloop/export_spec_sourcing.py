"""Sourcing tables. Composed into the snapshot spec by export_spec.

Parents before children: plans before their lines, contracts before
tiers/accruals/claims, consignment agreements before movements and
payables, VMI agreements before proposals. ``spare_profiles`` only
references consumables, which the purchasing spec already exports.
Column groups shared by several tables are declared once so the
snapshot shape cannot drift between sibling tables.
"""

from __future__ import annotations

_CODED = ("id", "code")
_AGREEMENT_HEAD = (*_CODED, "supplier_id", "plant_id", "consumable_id", "sku")
_CREATED = ("created_by", "notes", "created_at")
_TERM = ("starts_on", "ends_on", "status", *_CREATED)
_SETTLED = ("settled_on", "settlement_ref")

TABLES: dict[str, tuple[str, ...]] = {
    "purchase_plans": (
        *_CODED,
        "plant_id",
        "status",
        "as_of",
        "horizon_days",
        "window_days",
        "service_level_percent",
        "created_by",
        "approved_by",
        "notes",
        "created_at",
    ),
    "purchase_plan_lines": (
        "id",
        "plan_id",
        "consumable_id",
        "supplier_id",
        "sku",
        "status",
        "on_hand",
        "on_order",
        "daily_mean_milli",
        "daily_stddev_milli",
        "lead_time_days",
        "safety_stock",
        "reorder_point",
        "need_quantity",
        "packs",
        "pack_quantity",
        "unit_price_cents",
        "estimated_cost_cents",
        "need_by_on",
        "order_by_on",
        "purchase_order_id",
        "reason",
    ),
    "supplier_contracts": (*_CODED, "supplier_id", "title", "basis", *_TERM),
    "rebate_tiers": ("id", "contract_id", "threshold_cents", "rate_bps"),
    "rebate_accruals": (
        "id",
        "contract_id",
        "period_start",
        "period_end",
        "spend_cents",
        "rate_bps",
        "accrued_cents",
        "computed_by",
        "created_at",
    ),
    "rebate_claims": (
        *_CODED,
        "contract_id",
        "accrual_id",
        "amount_cents",
        "status",
        "submitted_on",
        *_SETTLED,
        *_CREATED,
    ),
    "consignment_agreements": (
        *_AGREEMENT_HEAD,
        "unit_price_millicents",
        "max_quantity",
        "held_quantity",
        *_TERM,
    ),
    "consignment_movements": (
        "id",
        "agreement_id",
        "kind",
        "quantity",
        "payable_cents",
        "occurred_on",
        "reference",
        "actor",
        "created_at",
    ),
    "consignment_payables": (
        *_CODED,
        "agreement_id",
        "movement_id",
        "quantity",
        "amount_cents",
        "status",
        "due_on",
        *_SETTLED,
        "created_at",
    ),
    "vmi_agreements": (
        *_AGREEMENT_HEAD,
        "min_quantity",
        "max_quantity",
        "review_days",
        "status",
        "starts_on",
        *_CREATED,
    ),
    "vmi_proposals": (
        *_CODED,
        "agreement_id",
        "proposed_on",
        "on_hand",
        "packs",
        "pack_quantity",
        "unit_price_cents",
        "status",
        "decided_by",
        "purchase_order_id",
        "notes",
        "created_at",
    ),
    "spare_profiles": (
        "id",
        "consumable_id",
        "criticality",
        "lead_time_days",
        "unit_cost_cents",
        "holding_rate_bps",
        "stockout_cost_cents",
        "service_level_percent",
        "min_quantity",
        "max_quantity",
        "review_days",
        "notes",
        "updated_by",
        "updated_at",
    ),
}
