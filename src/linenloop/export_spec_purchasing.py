"""Purchasing and stores tables. Composed into the snapshot spec by export_spec."""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "suppliers": column_tuple(
        "id code name email phone address payment_terms_days lead_time_days status created_at "
    ),
    "consumables": column_tuple(
        "id code name category unit reorder_level safety_stock storage_location "
        "hazard_class status created_at "
    ),
    "consumable_balances": column_tuple("consumable_id plant_id quantity"),
    "consumable_movements": column_tuple(
        "id consumable_id plant_id delta unit_cost_millicents reason reference actor created_at "
    ),
    "stock_layers": column_tuple(
        "id consumable_id plant_id quantity_remaining quantity_received "
        "total_cost_cents received_on source_ref created_at "
    ),
    "supplier_products": column_tuple(
        "id supplier_id sku name unit unit_price_cents consumable_id item_id "
        "pack_quantity min_order_quantity status created_at "
    ),
    "purchase_orders": column_tuple(
        "id code supplier_id plant_id status ordered_on expected_on created_by "
        "approved_by notes created_at "
    ),
    "purchase_order_lines": column_tuple(
        "id purchase_order_id sku name consumable_id item_id quantity unit_price_cents "
        "received_quantity "
    ),
    "goods_receipts": column_tuple(
        "id code purchase_order_id received_on status received_by notes created_at"
    ),
    "goods_receipt_lines": column_tuple(
        "receipt_id purchase_order_line_id quantity_accepted quantity_rejected rejection_reason "
    ),
    "supplier_invoices": column_tuple(
        "id code supplier_id purchase_order_id invoice_number issued_on due_on "
        "amount_cents tax_cents status match_detail created_at "
    ),
    "supplier_invoice_lines": column_tuple(
        "invoice_id purchase_order_line_id quantity unit_price_cents"
    ),
    "supplier_payments": column_tuple(
        "id code supplier_invoice_id amount_cents paid_on method reference created_at"
    ),
    "dosing_rules": column_tuple(
        "id program consumable_id quantity_per_kg minimum_quantity created_at"
    ),
    "cycle_counts": column_tuple(
        "id code plant_id status planned_on counted_by approved_by created_at"
    ),
    "cycle_count_lines": column_tuple(
        "count_id item_id location system_quantity counted_quantity abc_class"
    ),
}
